#include <qwan/qbin.hpp>

#include <iostream>
#include <string>

int main(int argc, char** argv) {
    const std::string path = argc > 1 ? argv[1] : "compiled/qwan.qbin";
    const std::string prompt = argc > 2 ? argv[2] : "build an api for a shop";
    const bool show_trace = argc > 3 && std::string(argv[3]) == "--trace";

    std::string error;
    auto model = qwan::Model::open(path, error);
    if (!model) {
        std::cerr << "open failed: " << error << "\n";
        return 1;
    }
    qwan::AskOptions opts;
    opts.trace = show_trace;
    std::cout << model->ask(prompt, opts) << "\n";
    if (show_trace) std::cerr << model->last_trace() << "\n";
    return 0;
}
