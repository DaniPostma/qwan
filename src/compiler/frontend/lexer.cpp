#include "lexer.hpp"

#include <cerrno>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unordered_map>

namespace qwan::compiler::frontend {

const char* tokenKindName(TokenKind kind) {
    switch (kind) {
        case TokenKind::Eof: return "end of file";
        case TokenKind::Invalid: return "invalid token";
        case TokenKind::Identifier: return "identifier";
        case TokenKind::Number: return "number";
        case TokenKind::String: return "string";
        case TokenKind::DType: return "dtype";
        case TokenKind::KwQms: return "'qms'";
        case TokenKind::KwImport: return "'import'";
        case TokenKind::KwAs: return "'as'";
        case TokenKind::KwModel: return "'model'";
        case TokenKind::KwMeta: return "'meta'";
        case TokenKind::KwTokenizer: return "'tokenizer'";
        case TokenKind::KwTensor: return "'tensor'";
        case TokenKind::KwOp: return "'op'";
        case TokenKind::KwGraph: return "'graph'";
        case TokenKind::KwInput: return "'input'";
        case TokenKind::KwOutput: return "'output'";
        case TokenKind::KwNode: return "'node'";
        case TokenKind::KwTrain: return "'train'";
        case TokenKind::KwLet: return "'let'";
        case TokenKind::KwReturn: return "'return'";
        case TokenKind::KwTrue: return "'true'";
        case TokenKind::KwFalse: return "'false'";
        case TokenKind::KwNull: return "'null'";
        case TokenKind::KwZeros: return "'zeros'";
        case TokenKind::KwOnes: return "'ones'";
        case TokenKind::KwConst: return "'const'";
        case TokenKind::KwFile: return "'file'";
        case TokenKind::KwInline: return "'inline'";
        case TokenKind::KwQuant: return "'quant'";
        case TokenKind::KwPerTensor: return "'per_tensor'";
        case TokenKind::KwPerChannel: return "'per_channel'";
        case TokenKind::KwPerGroup: return "'per_group'";
        case TokenKind::KwVersion: return "'version'";
        case TokenKind::KwAttr: return "'attr'";
        case TokenKind::LParen: return "'('";
        case TokenKind::RParen: return "')'";
        case TokenKind::LBracket: return "'['";
        case TokenKind::RBracket: return "']'";
        case TokenKind::LBrace: return "'{'";
        case TokenKind::RBrace: return "'}'";
        case TokenKind::Comma: return "','";
        case TokenKind::Semicolon: return "';'";
        case TokenKind::Colon: return "':'";
        case TokenKind::Dot: return "'.'";
        case TokenKind::Question: return "'?'";
        case TokenKind::At: return "'@'";
        case TokenKind::Arrow: return "'->'";
        case TokenKind::Plus: return "'+'";
        case TokenKind::Minus: return "'-'";
        case TokenKind::Star: return "'*'";
        case TokenKind::Slash: return "'/'";
        case TokenKind::Percent: return "'%'";
        case TokenKind::Assign: return "'='";
        case TokenKind::EqEq: return "'=='";
        case TokenKind::NotEq: return "'!='";
        case TokenKind::Less: return "'<'";
        case TokenKind::LessEq: return "'<='";
        case TokenKind::Greater: return "'>'";
        case TokenKind::GreaterEq: return "'>='";
        case TokenKind::Bang: return "'!'";
        case TokenKind::AndAnd: return "'&&'";
        case TokenKind::OrOr: return "'||'";
    }
    return "token";
}

bool isKeywordKind(TokenKind kind) {
    switch (kind) {
        case TokenKind::KwQms:
        case TokenKind::KwImport:
        case TokenKind::KwAs:
        case TokenKind::KwModel:
        case TokenKind::KwMeta:
        case TokenKind::KwTokenizer:
        case TokenKind::KwTensor:
        case TokenKind::KwOp:
        case TokenKind::KwGraph:
        case TokenKind::KwInput:
        case TokenKind::KwOutput:
        case TokenKind::KwNode:
        case TokenKind::KwTrain:
        case TokenKind::KwLet:
        case TokenKind::KwReturn:
        case TokenKind::KwTrue:
        case TokenKind::KwFalse:
        case TokenKind::KwNull:
        case TokenKind::KwZeros:
        case TokenKind::KwOnes:
        case TokenKind::KwConst:
        case TokenKind::KwFile:
        case TokenKind::KwInline:
        case TokenKind::KwQuant:
        case TokenKind::KwPerTensor:
        case TokenKind::KwPerChannel:
        case TokenKind::KwPerGroup:
        case TokenKind::KwVersion:
        case TokenKind::KwAttr:
        case TokenKind::DType:
            return true;
        default:
            return false;
    }
}

bool isDTypeToken(TokenKind kind) { return kind == TokenKind::DType; }

namespace {

bool isIdentStart(char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_';
}
bool isIdentContinue(char c) {
    return isIdentStart(c) || (c >= '0' && c <= '9');
}
bool isDigit(char c) { return c >= '0' && c <= '9'; }
bool isHexDigit(char c) {
    return isDigit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}
int hexValue(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

const std::unordered_map<std::string, TokenKind>& keywordTable() {
    static const std::unordered_map<std::string, TokenKind> table = {
        {"qms", TokenKind::KwQms},
        {"import", TokenKind::KwImport},
        {"as", TokenKind::KwAs},
        {"model", TokenKind::KwModel},
        {"meta", TokenKind::KwMeta},
        {"tokenizer", TokenKind::KwTokenizer},
        {"tensor", TokenKind::KwTensor},
        {"op", TokenKind::KwOp},
        {"graph", TokenKind::KwGraph},
        {"input", TokenKind::KwInput},
        {"output", TokenKind::KwOutput},
        {"node", TokenKind::KwNode},
        {"train", TokenKind::KwTrain},
        {"let", TokenKind::KwLet},
        {"return", TokenKind::KwReturn},
        {"true", TokenKind::KwTrue},
        {"false", TokenKind::KwFalse},
        {"null", TokenKind::KwNull},
        {"zeros", TokenKind::KwZeros},
        {"ones", TokenKind::KwOnes},
        {"const", TokenKind::KwConst},
        {"file", TokenKind::KwFile},
        {"inline", TokenKind::KwInline},
        {"quant", TokenKind::KwQuant},
        {"per_tensor", TokenKind::KwPerTensor},
        {"per_channel", TokenKind::KwPerChannel},
        {"per_group", TokenKind::KwPerGroup},
        {"f32", TokenKind::DType},
        {"f16", TokenKind::DType},
        {"i8", TokenKind::DType},
        {"i4", TokenKind::DType},
        {"i32", TokenKind::DType},
        {"u32", TokenKind::DType},
        {"u8", TokenKind::DType},
        {"bool", TokenKind::DType},
        {"version", TokenKind::KwVersion},
        {"attr", TokenKind::KwAttr},
    };
    return table;
}

void appendUtf8(std::string& out, unsigned int cp) {
    if (cp <= 0x7F) {
        out.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FF) {
        out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
        out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0x10FFFF) {
        out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
}

} // namespace

Lexer::Lexer(const std::string& source, std::string fileName,
             DiagnosticBag& diagnostics)
    : source_(source), file_(std::move(fileName)), diagnostics_(diagnostics) {}

char Lexer::peek(std::size_t lookahead) const {
    std::size_t idx = offset_ + lookahead;
    return idx < source_.size() ? source_[idx] : '\0';
}

bool Lexer::atEnd() const { return offset_ >= source_.size(); }

char Lexer::advance() {
    if (atEnd()) return '\0';
    char c = source_[offset_++];
    if (c == '\r') {
        if (offset_ < source_.size() && source_[offset_] == '\n') ++offset_;
        ++line_;
        column_ = 1;
        return '\n';
    }
    if (c == '\n') {
        ++line_;
        column_ = 1;
        return '\n';
    }
    ++column_;
    return c;
}

bool Lexer::match(char expected) {
    if (peek() != expected) return false;
    advance();
    return true;
}

void Lexer::reportError(const std::string& code, const std::string& message,
                        const Position& begin) {
    diagnostics_.error(code, message, makeSpan(begin, position()), file_);
}

void Lexer::validateUtf8() {
    if (utf8Checked_) return;
    utf8Checked_ = true;
    std::size_t i = 0;
    if (source_.size() >= 3 &&
        static_cast<unsigned char>(source_[0]) == 0xEF &&
        static_cast<unsigned char>(source_[1]) == 0xBB &&
        static_cast<unsigned char>(source_[2]) == 0xBF) {
        i = 3;
    }
    std::uint32_t line = 1;
    std::uint32_t col = 1;
    while (i < source_.size()) {
        unsigned char b = static_cast<unsigned char>(source_[i]);
        std::size_t len = 0;
        unsigned int cp = 0;
        if (b < 0x80) {
            if (b == '\r') {
                if (i + 1 < source_.size() && source_[i + 1] == '\n') ++i;
                ++line;
                col = 1;
            } else if (b == '\n') {
                ++line;
                col = 1;
            } else {
                ++col;
            }
            ++i;
            continue;
        } else if ((b & 0xE0) == 0xC0) {
            len = 2;
            cp = b & 0x1F;
        } else if ((b & 0xF0) == 0xE0) {
            len = 3;
            cp = b & 0x0F;
        } else if ((b & 0xF8) == 0xF0) {
            len = 4;
            cp = b & 0x07;
        } else {
            Position p{offset_, line, col};
            diagnostics_.error(diag::lexicalError(), "invalid UTF-8 start byte",
                               makeSpan(p, p), file_);
            ++i;
            ++col;
            continue;
        }
        bool ok = i + len <= source_.size();
        if (ok) {
            for (std::size_t k = 1; k < len; ++k) {
                unsigned char c = static_cast<unsigned char>(source_[i + k]);
                if ((c & 0xC0) != 0x80) {
                    ok = false;
                    break;
                }
                cp = (cp << 6) | (c & 0x3F);
            }
        }
        bool overlong = (len == 2 && cp < 0x80) ||
                        (len == 3 && cp < 0x800) ||
                        (len == 4 && cp < 0x10000);
        bool surrogate = cp >= 0xD800 && cp <= 0xDFFF;
        bool tooLarge = cp > 0x10FFFF;
        if (!ok || overlong || surrogate || tooLarge) {
            Position p{offset_, line, col};
            std::string file = file_;
            diagnostics_.error(diag::lexicalError(), "invalid UTF-8 sequence",
                               makeSpan(p, p), file);
            ++i;
            ++col;
            continue;
        }
        i += len;
        ++col;
    }
}

void Lexer::skipLineComment() {
    while (!atEnd() && peek() != '\n' && peek() != '\r') advance();
}

void Lexer::skipBlockComment() {
    Position start = position();
    advance(); // '/'
    advance(); // '*'
    while (!atEnd()) {
        if (peek() == '*' && peek(1) == '/') {
            advance();
            advance();
            return;
        }
        advance();
    }
    diagnostics_.error(diag::unterminated(), "unterminated block comment",
                       makeSpan(start, position()), file_,
                       "add '*/' to close the comment");
}

Token Lexer::lexIdentifierOrKeyword(Position begin) {
    std::string text;
    while (!atEnd() && isIdentContinue(peek())) {
        text.push_back(advance());
    }
    Token tok;
    tok.text = text;
    const auto& kw = keywordTable();
    auto it = kw.find(text);
    tok.kind = it == kw.end() ? TokenKind::Identifier : it->second;
    if (tok.kind == TokenKind::DType) {
        tok.value = text;
    }
    tok.span = makeSpan(begin, position());
    return tok;
}

Token Lexer::lexNumber(Position begin) {
    Token tok;
    tok.kind = TokenKind::Number;
    std::string text;
    bool isHex = false;
    bool isFloat = false;

    if (peek() == '0' && (peek(1) == 'x' || peek(1) == 'X')) {
        isHex = true;
        text.push_back(advance());
        text.push_back(advance());
        std::size_t digits = 0;
        while (!atEnd() && isHexDigit(peek())) {
            text.push_back(advance());
            ++digits;
        }
        if (digits == 0) {
            diagnostics_.error(diag::lexicalError(),
                               "hexadecimal literal requires at least one digit",
                               makeSpan(begin, position()), file_);
        }
        unsigned long long value = 0;
        bool overflow = false;
        for (std::size_t i = 2; i < text.size(); ++i) {
            int d = hexValue(text[i]);
            if (value > (static_cast<unsigned long long>(LLONG_MAX) - d) / 16) {
                overflow = true;
                break;
            }
            value = value * 16 + static_cast<unsigned>(d);
        }
        if (overflow) {
            diagnostics_.error(diag::lexicalError(),
                               "integer literal overflows signed 64-bit range",
                               makeSpan(begin, position()), file_);
        }
        tok.intValue = overflow ? 0 : static_cast<std::int64_t>(value);
    } else {
        while (!atEnd() && isDigit(peek())) text.push_back(advance());
        if (peek() == '.' && peek(1) != '.') {
            isFloat = true;
            text.push_back(advance());
            while (!atEnd() && isDigit(peek())) text.push_back(advance());
        }
        if (peek() == 'e' || peek() == 'E') {
            isFloat = true;
            text.push_back(advance());
            if (peek() == '+' || peek() == '-') text.push_back(advance());
            std::size_t expDigits = 0;
            while (!atEnd() && isDigit(peek())) {
                text.push_back(advance());
                ++expDigits;
            }
            if (expDigits == 0) {
                diagnostics_.error(diag::lexicalError(),
                                   "exponent requires at least one digit",
                                   makeSpan(begin, position()), file_);
            }
        }
        if (!isFloat) {
            errno = 0;
            char* end = nullptr;
            long long value = std::strtoll(text.c_str(), &end, 10);
            if (errno == ERANGE || (end && *end != '\0')) {
                diagnostics_.error(diag::lexicalError(),
                                   "integer literal overflows signed 64-bit range",
                                   makeSpan(begin, position()), file_);
                tok.intValue = 0;
            } else {
                tok.intValue = static_cast<std::int64_t>(value);
            }
        } else {
            errno = 0;
            char* end = nullptr;
            double value = std::strtod(text.c_str(), &end);
            if (errno == ERANGE || !std::isfinite(value) ||
                (end && *end != '\0')) {
                diagnostics_.error(diag::lexicalError(),
                                   "floating literal is not finite or malformed",
                                   makeSpan(begin, position()), file_);
                value = 0.0;
            }
            tok.floatValue = value;
            tok.isFloat = true;
        }
    }

    if (!atEnd() && (isIdentStart(peek()) || isDigit(peek()))) {
        // Consume the offending suffix so recovery stays deterministic.
        std::string bad;
        while (!atEnd() && isIdentContinue(peek())) bad.push_back(advance());
        diagnostics_.error(diag::lexicalError(),
                           "invalid numeric suffix '" + bad + "'",
                           makeSpan(begin, position()), file_);
    }
    (void)isHex;
    tok.text = text;
    tok.span = makeSpan(begin, position());
    return tok;
}

Token Lexer::lexString(Position begin) {
    Token tok;
    tok.kind = TokenKind::String;
    Position contentStart = begin;
    std::string raw;
    raw.push_back(advance()); // opening quote
    std::string value;
    bool closed = false;
    while (!atEnd()) {
        char c = peek();
        if (c == '"') {
            raw.push_back(advance());
            closed = true;
            break;
        }
        if (c == '\n' || c == '\r') {
            diagnostics_.error(diag::unterminated(),
                               "unterminated string literal",
                               makeSpan(begin, position()), file_,
                               "string literals must stay on one line");
            break;
        }
        raw.push_back(advance());
        if (c != '\\') {
            value.push_back(c);
            continue;
        }
        if (atEnd()) break;
        Position escPos = position();
        char e = peek();
        if (e == '\\') {
            raw.push_back(advance());
            value.push_back('\\');
        } else if (e == '"') {
            raw.push_back(advance());
            value.push_back('"');
        } else if (e == 'n') {
            raw.push_back(advance());
            value.push_back('\n');
        } else if (e == 'r') {
            raw.push_back(advance());
            value.push_back('\r');
        } else if (e == 't') {
            raw.push_back(advance());
            value.push_back('\t');
        } else if (e == '0') {
            raw.push_back(advance());
            value.push_back('\0');
        } else if (e == 'x') {
            raw.push_back(advance());
            int h1 = hexValue(peek());
            int h2 = hexValue(peek(1));
            if (h1 < 0 || h2 < 0) {
                diagnostics_.error(diag::lexicalError(),
                                   "\\x escape requires two hexadecimal digits",
                                   makeSpan(escPos, position()), file_);
                while (!atEnd() && isHexDigit(peek())) raw.push_back(advance());
            } else {
                raw.push_back(advance());
                raw.push_back(advance());
                value.push_back(static_cast<char>((h1 << 4) | h2));
            }
        } else if (e == 'u') {
            raw.push_back(advance());
            if (peek() != '{') {
                diagnostics_.error(diag::lexicalError(),
                                   "\\u escape requires '{' and hex digits",
                                   makeSpan(escPos, position()), file_);
            } else {
                raw.push_back(advance());
                unsigned int cp = 0;
                std::size_t digits = 0;
                bool overflow = false;
                while (!atEnd() && peek() != '}' && isHexDigit(peek())) {
                    raw.push_back(advance());
                    if (digits < 8) {
                        cp = cp * 16 + static_cast<unsigned>(hexValue(raw.back()));
                    } else {
                        overflow = true;
                    }
                    ++digits;
                }
                if (peek() == '}') {
                    raw.push_back(advance());
                } else {
                    diagnostics_.error(diag::lexicalError(),
                                       "unterminated \\u{...} escape",
                                       makeSpan(escPos, position()), file_);
                }
                bool valid = digits >= 1 && digits <= 6 && !overflow &&
                             cp <= 0x10FFFF &&
                             !(cp >= 0xD800 && cp <= 0xDFFF);
                if (!valid) {
                    diagnostics_.error(diag::lexicalError(),
                                       "invalid Unicode scalar in \\u{...} escape",
                                       makeSpan(escPos, position()), file_);
                } else {
                    appendUtf8(value, cp);
                }
            }
        } else {
            raw.push_back(advance());
            diagnostics_.error(diag::lexicalError(),
                               std::string("unknown escape '\\") + e + "'",
                               makeSpan(escPos, position()), file_);
            value.push_back(e);
        }
    }
    (void)contentStart;
    if (!closed && atEnd()) {
        diagnostics_.error(diag::unterminated(), "unterminated string literal",
                           makeSpan(begin, position()), file_);
    }
    tok.text = raw;
    tok.value = value;
    tok.span = makeSpan(begin, position());
    return tok;
}

Token Lexer::lexPunctOrOperator(Position begin) {
    Token tok;
    tok.kind = TokenKind::Invalid;
    char c = advance();
    auto emit = [&](TokenKind k) {
        tok.kind = k;
        tok.text.assign(1, static_cast<char>(c));
        tok.span = makeSpan(begin, position());
        return tok;
    };
    auto emit2 = [&](TokenKind k) {
        tok.kind = k;
        tok.text.assign(1, static_cast<char>(c));
        tok.text.push_back(static_cast<char>(advance()));
        tok.span = makeSpan(begin, position());
        return tok;
    };
    switch (c) {
        case '(': return emit(TokenKind::LParen);
        case ')': return emit(TokenKind::RParen);
        case '[': return emit(TokenKind::LBracket);
        case ']': return emit(TokenKind::RBracket);
        case '{': return emit(TokenKind::LBrace);
        case '}': return emit(TokenKind::RBrace);
        case ',': return emit(TokenKind::Comma);
        case ';': return emit(TokenKind::Semicolon);
        case ':': return emit(TokenKind::Colon);
        case '.': return emit(TokenKind::Dot);
        case '?': return emit(TokenKind::Question);
        case '@': return emit(TokenKind::At);
        case '+': return emit(TokenKind::Plus);
        case '*': return emit(TokenKind::Star);
        case '%': return emit(TokenKind::Percent);
        case '-':
            if (peek() == '>') return emit2(TokenKind::Arrow);
            return emit(TokenKind::Minus);
        case '=':
            if (peek() == '=') return emit2(TokenKind::EqEq);
            return emit(TokenKind::Assign);
        case '!':
            if (peek() == '=') return emit2(TokenKind::NotEq);
            return emit(TokenKind::Bang);
        case '<':
            if (peek() == '=') return emit2(TokenKind::LessEq);
            return emit(TokenKind::Less);
        case '>':
            if (peek() == '=') return emit2(TokenKind::GreaterEq);
            return emit(TokenKind::Greater);
        case '&':
            if (peek() == '&') return emit2(TokenKind::AndAnd);
            diagnostics_.error(diag::lexicalError(),
                               "unexpected character '&' (did you mean '&&'?)",
                               makeSpan(begin, position()), file_);
            return emit(TokenKind::Invalid);
        case '|':
            if (peek() == '|') return emit2(TokenKind::OrOr);
            diagnostics_.error(diag::lexicalError(),
                               "unexpected character '|' (did you mean '||'?)",
                               makeSpan(begin, position()), file_);
            return emit(TokenKind::Invalid);
        case '/':
            return emit(TokenKind::Slash);
        default: {
            std::string msg = "unexpected character '";
            if (c >= 32 && c < 127) {
                msg.push_back(c);
            } else {
                char buf[16];
                std::snprintf(buf, sizeof(buf), "\\x%02X",
                              static_cast<unsigned char>(c));
                msg += buf;
            }
            msg.push_back('\'');
            diagnostics_.error(diag::lexicalError(), msg,
                               makeSpan(begin, position()), file_);
            return emit(TokenKind::Invalid);
        }
    }
}

std::vector<Token> Lexer::tokenize() {
    validateUtf8();
    std::vector<Token> out;
    if (source_.size() >= 3 &&
        static_cast<unsigned char>(source_[0]) == 0xEF &&
        static_cast<unsigned char>(source_[1]) == 0xBB &&
        static_cast<unsigned char>(source_[2]) == 0xBF) {
        offset_ = 3;
    }
    while (!atEnd()) {
        char c = peek();
        if (c == ' ' || c == '\t' || c == '\f' || c == '\v') {
            advance();
            continue;
        }
        if (c == '\r' || c == '\n') {
            advance();
            continue;
        }
        if (c == '#' || (c == '/' && peek(1) == '/')) {
            skipLineComment();
            continue;
        }
        if (c == '/' && peek(1) == '*') {
            skipBlockComment();
            continue;
        }
        Position begin = position();
        Token tok;
        if (isIdentStart(c)) {
            tok = lexIdentifierOrKeyword(begin);
        } else if (isDigit(c) || (c == '.' && isDigit(peek(1)))) {
            tok = lexNumber(begin);
        } else if (c == '"') {
            tok = lexString(begin);
        } else {
            tok = lexPunctOrOperator(begin);
        }
        out.push_back(std::move(tok));
    }

    Token eof;
    eof.kind = TokenKind::Eof;
    eof.span = makeSpan(position(), position());
    out.push_back(std::move(eof));
    return out;
}

LexResult Lexer::lex(const std::string& source, std::string fileName) {
    LexResult result;
    result.diagnostics.setDefaultFile(fileName);
    Lexer lexer(source, std::move(fileName), result.diagnostics);
    result.tokens = lexer.tokenize();
    return result;
}

} // namespace qwan::compiler::frontend
