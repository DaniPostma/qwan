#include "builtin_tools.hpp"

#include "builtin_utils.hpp"

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <string>
#include <vector>

#if defined(__unix__) || defined(__APPLE__)
#include <cerrno>
#include <csignal>
#include <cstring>
#include <signal.h>
#include <time.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#define QWAN_TOOLS_POSIX_SHELL 1
#else
#define QWAN_TOOLS_POSIX_SHELL 0
#endif

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

Schema make_argv_item_schema() {
    return detail::make_string("Command argument", 0, 4096);
}

}  // namespace

ShellTool::ShellTool(ShellToolConfig config) : config_(config) {
    if (config_.max_output_bytes == 0) config_.max_output_bytes = 1;
    if (config_.max_stdin_bytes == 0) config_.max_stdin_bytes = 1;
    if (config_.max_timeout_ms == 0) config_.max_timeout_ms = 1;
    if (config_.default_timeout_ms == 0) config_.default_timeout_ms = 1;
    if (config_.default_timeout_ms > config_.max_timeout_ms) {
        config_.default_timeout_ms = config_.max_timeout_ms;
    }
}

ToolSpec ShellTool::spec() const {
    ToolSpec spec;
    spec.name = "shell";
    spec.description =
        "Run a constrained command. Supply either argv (preferred, no shell) "
        "or command (executed via /bin/sh after metacharacter and allowlist "
        "checks). Output is bounded and subprocesses are killed on timeout or "
        "cancellation.";
    spec.category = "shell";
    spec.read_only = false;
    spec.mutating = true;
    spec.shell_access = true;
    spec.idempotent = false;
    Schema params = detail::make_object("shell arguments");
    detail::add_property(
        params, "command",
        detail::make_string("Shell command string (mutually exclusive with argv)",
                            1, 8192),
        false);
    detail::add_property(
        params, "argv",
        detail::make_array(make_argv_item_schema(),
                           "Executable and arguments (no shell)", 1, 64),
        false);
    detail::add_property(
        params, "cwd",
        detail::make_string("Working directory inside workspace", 1, 4096),
        false);
    Schema stdin_schema = detail::make_string("Standard input data", 0, 0);
    detail::add_property(params, "stdin", std::move(stdin_schema), false);
    Schema timeout = detail::make_integer(
        "Timeout in milliseconds", true, 1.0, true,
        static_cast<double>(config_.max_timeout_ms));
    timeout.has_default = true;
    timeout.default_value =
        Json::number(static_cast<double>(config_.default_timeout_ms));
    detail::add_property(params, "timeout_ms", std::move(timeout), false);
    spec.parameters = std::move(params);
    return spec;
}

void ShellTool::describe_sandbox_request(const Json& arguments,
                                         SandboxRequest& request) const {
    const Json* command = arguments.find("command");
    if (command != nullptr && command->is_string()) {
        request.command = command->as_string();
    }
    const Json* argv = arguments.find("argv");
    if (argv != nullptr && argv->is_array()) {
        for (const auto& item : argv->as_array()) {
            if (item.is_string()) request.argv.push_back(item.as_string());
        }
    }
    const Json* cwd = arguments.find("cwd");
    if (cwd != nullptr && cwd->is_string()) {
        request.path = cwd->as_string();
    } else if (!request.path.empty()) {
        // keep executor-provided path hint
    }
    request.path_write = false;
}

#if QWAN_TOOLS_POSIX_SHELL

namespace {

struct ShellProcessResult {
    bool spawned = false;
    bool timed_out = false;
    bool cancelled = false;
    bool output_truncated = false;
    bool signaled = false;
    int exit_code = 0;
    int term_signal = 0;
    std::string stdout_data;
    std::string stderr_data;
    std::string error;
    std::uint64_t duration_ms = 0;
};

struct SigpipeBlock {
    sigset_t set;
    sigset_t old_set;
    bool active = false;
    SigpipeBlock() {
        sigemptyset(&set);
        sigaddset(&set, SIGPIPE);
        if (pthread_sigmask(SIG_BLOCK, &set, &old_set) == 0) {
            active = true;
        }
    }
    ~SigpipeBlock() {
        if (!active) return;
        sigset_t pending;
        if (sigpending(&pending) == 0 && sigismember(&pending, SIGPIPE)) {
            struct timespec zero;
            zero.tv_sec = 0;
            zero.tv_nsec = 0;
            sigtimedwait(&set, nullptr, &zero);
        }
        pthread_sigmask(SIG_SETMASK, &old_set, nullptr);
    }
};

void set_nonblocking(int fd) {
    const int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0) {
        fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    }
}

void close_fd(int& fd) {
    if (fd >= 0) {
        ::close(fd);
        fd = -1;
    }
}

ShellProcessResult run_shell_process(
    const std::vector<std::string>& exec_args, bool shell_mode,
    const std::string& cwd, const std::string& stdin_data,
    std::uint32_t timeout_ms, std::uint64_t max_output_bytes,
    const std::atomic<bool>* cancelled_flag) {
    ShellProcessResult result;
    const auto start = std::chrono::steady_clock::now();
    SigpipeBlock sigpipe_block;

    int in_pipe[2] = {-1, -1};
    int out_pipe[2] = {-1, -1};
    int err_pipe[2] = {-1, -1};
    if (pipe(in_pipe) != 0 || pipe(out_pipe) != 0 || pipe(err_pipe) != 0) {
        result.error = std::string("pipe failed: ") + std::strerror(errno);
        close_fd(in_pipe[0]);
        close_fd(in_pipe[1]);
        close_fd(out_pipe[0]);
        close_fd(out_pipe[1]);
        close_fd(err_pipe[0]);
        close_fd(err_pipe[1]);
        return result;
    }

    std::vector<std::string> program;
    if (shell_mode) {
        program = {"/bin/sh", "-c", exec_args.empty() ? "" : exec_args[0]};
    } else {
        program = exec_args;
    }
    std::vector<char*> cargv;
    cargv.reserve(program.size() + 1);
    for (auto& arg : program) {
        cargv.push_back(const_cast<char*>(arg.c_str()));
    }
    cargv.push_back(nullptr);

    const pid_t pid = fork();
    if (pid < 0) {
        result.error = std::string("fork failed: ") + std::strerror(errno);
        close_fd(in_pipe[0]);
        close_fd(in_pipe[1]);
        close_fd(out_pipe[0]);
        close_fd(out_pipe[1]);
        close_fd(err_pipe[0]);
        close_fd(err_pipe[1]);
        return result;
    }
    if (pid == 0) {
        // Child process.
        setpgid(0, 0);
        if (sigpipe_block.active) {
            sigprocmask(SIG_SETMASK, &sigpipe_block.old_set, nullptr);
        }
        signal(SIGPIPE, SIG_DFL);
        if (dup2(in_pipe[0], STDIN_FILENO) < 0 ||
            dup2(out_pipe[1], STDOUT_FILENO) < 0 ||
            dup2(err_pipe[1], STDERR_FILENO) < 0) {
            const char msg[] = "failed to wire stdio pipes\n";
            (void)!write(STDERR_FILENO, msg, sizeof(msg) - 1);
            _exit(126);
        }
        ::close(in_pipe[0]);
        ::close(in_pipe[1]);
        ::close(out_pipe[0]);
        ::close(out_pipe[1]);
        ::close(err_pipe[0]);
        ::close(err_pipe[1]);
        if (!cwd.empty() && chdir(cwd.c_str()) != 0) {
            const char msg[] = "failed to change directory\n";
            (void)!write(STDERR_FILENO, msg, sizeof(msg) - 1);
            _exit(126);
        }
        execvp(cargv[0], cargv.data());
        const char msg[] = "failed to execute command\n";
        (void)!write(STDERR_FILENO, msg, sizeof(msg) - 1);
        _exit(127);
    }

    // Parent process.
    result.spawned = true;
    setpgid(pid, pid);
    close_fd(in_pipe[0]);
    close_fd(out_pipe[1]);
    close_fd(err_pipe[1]);
    int stdin_fd = in_pipe[1];
    int stdout_fd = out_pipe[0];
    int stderr_fd = err_pipe[0];
    set_nonblocking(stdin_fd);
    set_nonblocking(stdout_fd);
    set_nonblocking(stderr_fd);

    std::size_t stdin_offset = 0;
    bool stdin_open = true;
    if (stdin_data.empty()) {
        close_fd(stdin_fd);
        stdin_open = false;
    }
    bool stdout_open = stdout_fd >= 0;
    bool stderr_open = stderr_fd >= 0;
    bool child_exited = false;
    int wait_status = 0;
    std::uint64_t output_bytes = 0;
    const auto deadline =
        start + std::chrono::milliseconds(static_cast<std::int64_t>(timeout_ms));
    bool kill_group = false;

    auto append_output = [&](std::string& dest, const char* data,
                             std::size_t size) {
        const std::uint64_t remaining =
            output_bytes >= max_output_bytes ? 0 : max_output_bytes - output_bytes;
        const std::size_t take =
            size < remaining ? size : static_cast<std::size_t>(remaining);
        if (take > 0) {
            dest.append(data, take);
            output_bytes += take;
        }
        if (take < size) {
            result.output_truncated = true;
            kill_group = true;
        }
    };

    while (true) {
        if (!child_exited) {
            pid_t w = 0;
            do {
                w = waitpid(pid, &wait_status, WNOHANG);
            } while (w < 0 && errno == EINTR);
            if (w == pid) {
                child_exited = true;
            } else if (w < 0 && errno == ECHILD) {
                child_exited = true;
            }
        }
        if (child_exited) {
            if (stdin_open) {
                close_fd(stdin_fd);
                stdin_open = false;
            }
            if (!stdout_open && !stderr_open) break;
        }
        if (kill_group) {
            result.timed_out = false;
            break;
        }
        if (cancelled_flag != nullptr && cancelled_flag->load()) {
            result.cancelled = true;
            kill_group = true;
            break;
        }
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            result.timed_out = true;
            kill_group = true;
            break;
        }

        struct pollfd fds[3];
        nfds_t count = 0;
        int out_index = -1;
        int err_index = -1;
        int in_index = -1;
        if (stdout_open && stdout_fd >= 0) {
            out_index = static_cast<int>(count);
            fds[count].fd = stdout_fd;
            fds[count].events = POLLIN;
            fds[count].revents = 0;
            ++count;
        }
        if (stderr_open && stderr_fd >= 0) {
            err_index = static_cast<int>(count);
            fds[count].fd = stderr_fd;
            fds[count].events = POLLIN;
            fds[count].revents = 0;
            ++count;
        }
        if (stdin_open && stdin_fd >= 0) {
            in_index = static_cast<int>(count);
            fds[count].fd = stdin_fd;
            fds[count].events = POLLOUT;
            fds[count].revents = 0;
            ++count;
        }
        const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(
            deadline - now).count();
        const int wait_ms =
            remaining <= 0 ? 0 : static_cast<int>(std::min<long long>(remaining, 50));
        int poll_result = 0;
        if (count > 0) {
            poll_result = ::poll(fds, count, wait_ms);
        } else {
            // Child running with no open pipes: sleep briefly.
            struct timespec ts;
            ts.tv_sec = 0;
            ts.tv_nsec = 20 * 1000 * 1000;
            nanosleep(&ts, nullptr);
            continue;
        }
        if (poll_result < 0) {
            if (errno == EINTR) continue;
            result.error = std::string("poll failed: ") + std::strerror(errno);
            kill_group = true;
            break;
        }
        if (poll_result == 0) continue;

        if (in_index >= 0) {
            const short revents = fds[in_index].revents;
            if (revents & (POLLERR | POLLHUP | POLLNVAL)) {
                close_fd(stdin_fd);
                stdin_open = false;
            } else if (revents & POLLOUT) {
                const std::size_t chunk = std::min<std::size_t>(
                    stdin_data.size() - stdin_offset, 65536);
                ssize_t written = 0;
                do {
                    written = ::write(stdin_fd,
                                      stdin_data.data() + stdin_offset, chunk);
                } while (written < 0 && errno == EINTR);
                if (written > 0) {
                    stdin_offset += static_cast<std::size_t>(written);
                    if (stdin_offset >= stdin_data.size()) {
                        close_fd(stdin_fd);
                        stdin_open = false;
                    }
                } else if (written < 0 && errno != EAGAIN &&
                           errno != EWOULDBLOCK) {
                    close_fd(stdin_fd);
                    stdin_open = false;
                }
            }
        }
        auto read_stream = [&](int index, int& fd, bool& open,
                               std::string& dest) {
            if (index < 0) return;
            const short revents = fds[index].revents;
            if (!(revents & (POLLIN | POLLHUP | POLLERR | POLLNVAL))) return;
            char buffer[16384];
            for (;;) {
                const ssize_t n = ::read(fd, buffer, sizeof(buffer));
                if (n > 0) {
                    append_output(dest, buffer, static_cast<std::size_t>(n));
                    if (kill_group) return;
                } else if (n == 0) {
                    close_fd(fd);
                    open = false;
                    return;
                } else if (errno == EINTR) {
                    continue;
                } else if (errno == EAGAIN || errno == EWOULDBLOCK) {
                    return;
                } else {
                    close_fd(fd);
                    open = false;
                    return;
                }
            }
        };
        if (out_index >= 0) {
            read_stream(out_index, stdout_fd, stdout_open,
                        result.stdout_data);
        }
        if (!kill_group && err_index >= 0) {
            read_stream(err_index, stderr_fd, stderr_open,
                        result.stderr_data);
        }
        if (kill_group) break;
    }

    close_fd(stdin_fd);
    close_fd(stdout_fd);
    close_fd(stderr_fd);

    if (!child_exited) {
        // Kill the whole process group, then wait for the direct child.
        kill(-pid, SIGKILL);
        kill(pid, SIGKILL);
        for (;;) {
            const pid_t w = waitpid(pid, &wait_status, 0);
            if (w == pid) {
                child_exited = true;
                break;
            }
            if (w < 0 && errno == EINTR) continue;
            break;
        }
    } else if (kill_group) {
        // Ensure background descendants in the group are gone too.
        kill(-pid, SIGKILL);
    }

    if (child_exited) {
        if (WIFEXITED(wait_status)) {
            result.exit_code = WEXITSTATUS(wait_status);
        } else if (WIFSIGNALED(wait_status)) {
            result.signaled = true;
            result.term_signal = WTERMSIG(wait_status);
            result.exit_code = 128 + result.term_signal;
        }
    }
    const auto end = std::chrono::steady_clock::now();
    result.duration_ms = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(end - start)
            .count());
    return result;
}

}  // namespace

#endif  // QWAN_TOOLS_POSIX_SHELL

ToolResult ShellTool::invoke(const Json& arguments, ToolContext& context) {
    const Json* command_value = arguments.find("command");
    const Json* argv_value = arguments.find("argv");
    const bool has_command = command_value != nullptr && command_value->is_string();
    const bool has_argv = argv_value != nullptr && argv_value->is_array();
    if (has_command == has_argv) {
        return ToolResult::failure(
            "invalid_arguments",
            "provide exactly one of 'command' or 'argv'", false);
    }
    std::vector<std::string> exec_args;
    bool shell_mode = false;
    std::string command_text;
    if (has_command) {
        shell_mode = true;
        command_text = command_value->as_string();
        if (detail::trim_string(command_text).empty()) {
            return ToolResult::failure("invalid_arguments",
                                       "command must not be empty", false);
        }
        if (command_text.size() > 8192) {
            return ToolResult::failure("invalid_arguments",
                                       "command exceeds 8192 bytes", false);
        }
        if (context.policy != nullptr) {
            const PolicyDecision decision =
                context.policy->check_shell_command(command_text);
            if (context.trace != nullptr) {
                context.trace->record_permission(
                    "shell", context.call_id,
                    permission_decision_name(decision.decision),
                    decision.reason, decision.rule);
            }
            if (!decision.allowed()) return detail::denied_result(decision);
        } else {
            PermissionPolicy local;
            local.allowed_tools.push_back("shell");
            local.shell_allowed_commands = config_.allowed_commands;
            local.shell_denied_commands = config_.denied_commands;
            local.shell_denied_substrings = config_.denied_substrings;
            local.shell_allow_metacharacters = config_.allow_metacharacters;
            const PolicyDecision decision =
                local.check_shell_command(command_text);
            if (!decision.allowed()) return detail::denied_result(decision);
        }
        exec_args.push_back(command_text);
    } else {
        if (argv_value->as_array().empty() ||
            argv_value->as_array().size() > 64) {
            return ToolResult::failure(
                "invalid_arguments",
                "argv must contain 1..64 entries", false);
        }
        for (const auto& item : argv_value->as_array()) {
            if (!item.is_string()) {
                return ToolResult::failure(
                    "invalid_arguments", "argv entries must be strings", false);
            }
            if (item.as_string().size() > 4096) {
                return ToolResult::failure(
                    "invalid_arguments", "argv entry too long", false);
            }
            exec_args.push_back(item.as_string());
        }
        if (exec_args.empty() || exec_args[0].empty()) {
            return ToolResult::failure("invalid_arguments",
                                       "argv must include executable", false);
        }
        if (context.policy != nullptr) {
            const PolicyDecision decision =
                context.policy->check_shell_argv(exec_args);
            if (context.trace != nullptr) {
                context.trace->record_permission(
                    "shell", context.call_id,
                    permission_decision_name(decision.decision),
                    decision.reason, decision.rule);
            }
            if (!decision.allowed()) return detail::denied_result(decision);
        } else {
            PermissionPolicy local;
            local.allowed_tools.push_back("shell");
            local.shell_allowed_commands = config_.allowed_commands;
            local.shell_denied_commands = config_.denied_commands;
            local.shell_denied_substrings = config_.denied_substrings;
            const PolicyDecision decision =
                local.check_shell_argv(exec_args);
            if (!decision.allowed()) return detail::denied_result(decision);
        }
    }

    // Resolve the working directory and confine it to workspace/policy.
    namespace fs = std::filesystem;
    std::string cwd_raw;
    if (const Json* cwd_value = arguments.find("cwd")) {
        if (cwd_value->is_string()) cwd_raw = cwd_value->as_string();
    }
    if (cwd_raw.empty()) {
        cwd_raw = context.workspace.empty() ? "." : context.workspace;
    }
    fs::path cwd;
    std::string cwd_error;
    if (!detail::canonicalize_path(cwd_raw, cwd, cwd_error)) {
        return ToolResult::failure("invalid_path", cwd_error, false);
    }
    std::error_code ec;
    if (!fs::exists(cwd, ec) || !fs::is_directory(cwd, ec)) {
        return ToolResult::failure(
            "not_directory",
            "working directory not found: " + cwd.generic_string(), false);
    }
    if (config_.restrict_cwd_to_workspace) {
        fs::path workspace;
        std::string workspace_error;
        const std::string workspace_raw =
            context.workspace.empty() ? "." : context.workspace;
        if (!detail::canonicalize_path(workspace_raw, workspace,
                                       workspace_error) ||
            !detail::path_is_within(cwd, workspace)) {
            return ToolResult::failure(
                "permission_denied",
                "working directory is outside workspace: " +
                    cwd.generic_string(),
                false);
        }
    }
    ToolResult denied;
    if (!detail::check_path_policy(context, "shell", cwd_raw, cwd, false,
                                   denied)) {
        return denied;
    }

    std::string stdin_data;
    if (const Json* stdin_value = arguments.find("stdin")) {
        if (stdin_value->is_string()) {
            if (stdin_value->as_string().size() > config_.max_stdin_bytes) {
                return ToolResult::failure(
                    "limit_exceeded",
                    "stdin exceeds limit " +
                        std::to_string(config_.max_stdin_bytes),
                    false);
            }
            stdin_data = stdin_value->as_string();
        }
    }
    std::uint32_t timeout_ms = config_.default_timeout_ms;
    if (const Json* timeout_value = arguments.find("timeout_ms")) {
        std::uint64_t parsed = 0;
        if (!detail::parse_nonnegative_int(*timeout_value, parsed) ||
            parsed == 0 || parsed > config_.max_timeout_ms) {
            return ToolResult::failure(
                "invalid_arguments",
                "timeout_ms must be in [1, " +
                    std::to_string(config_.max_timeout_ms) + "]", false);
        }
        timeout_ms = static_cast<std::uint32_t>(parsed);
    }

#if !QWAN_TOOLS_POSIX_SHELL
    (void)exec_args;
    (void)shell_mode;
    (void)stdin_data;
    (void)timeout_ms;
    return ToolResult::failure(
        "unsupported", "shell execution is not supported on this platform",
        false);
#else
    ShellProcessResult process = run_shell_process(
        exec_args, shell_mode, cwd.generic_string(), stdin_data, timeout_ms,
        config_.max_output_bytes, context.cancelled);

    Json payload = Json::object();
    payload.set("stdout", Json::string(process.stdout_data));
    payload.set("stderr", Json::string(process.stderr_data));
    payload.set("exit_code", Json::number(static_cast<double>(process.exit_code)));
    payload.set("signaled", Json::boolean(process.signaled));
    if (process.signaled) {
        payload.set("signal", Json::number(process.term_signal));
    }
    payload.set("cwd", Json::string(cwd.generic_string()));
    payload.set("timed_out", Json::boolean(process.timed_out));
    payload.set("cancelled", Json::boolean(process.cancelled));
    payload.set("output_truncated", Json::boolean(process.output_truncated));
    payload.set("duration_ms",
                Json::number(static_cast<double>(process.duration_ms)));

    if (!process.spawned) {
        ToolResult failure = ToolResult::failure(
            "execution_error",
            process.error.empty() ? "failed to spawn process" : process.error,
            true);
        failure.metadata = payload;
        failure.content = std::move(payload);
        return failure;
    }
    if (process.cancelled) {
        ToolResult failure = ToolResult::failure(
            "cancelled", "shell command cancelled", false);
        failure.metadata = payload;
        failure.content = std::move(payload);
        return failure;
    }
    if (process.timed_out) {
        ToolResult failure = ToolResult::failure(
            "timeout", "shell command timed out after " +
                           std::to_string(timeout_ms) + " ms",
            true);
        failure.metadata = payload;
        failure.metadata.set("timed_out", Json::boolean(true));
        failure.content = std::move(payload);
        return failure;
    }
    return ToolResult::success(std::move(payload));
#endif
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
