#include "lexer.hpp"

#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <unordered_map>

namespace qwan::compiler::frontend {

const char* tokenKindName(TokenKind kind) {
    switch (kind) {
        case TokenKind::Eof: return "end of file";
        case TokenKind::Invalid: return "invalid token";
        case TokenKind::Newline: return "newline";
        case TokenKind::Identifier: return "identifier";
        case TokenKind::Number: return "number";
        case TokenKind::String: return "string";
        case TokenKind::KwVersion: return "'version'";
        case TokenKind::KwImport: return "'import'";
        case TokenKind::KwAs: return "'as'";
        case TokenKind::KwModel: return "'model'";
        case TokenKind::KwTensor: return "'tensor'";
        case TokenKind::KwOp: return "'op'";
        case TokenKind::KwGraph: return "'graph'";
        case TokenKind::KwTrain: return "'train'";
        case TokenKind::KwInput: return "'input'";
        case TokenKind::KwOutput: return "'output'";
        case TokenKind::KwLet: return "'let'";
        case TokenKind::KwConst: return "'const'";
        case TokenKind::KwIf: return "'if'";
        case TokenKind::KwElse: return "'else'";
        case TokenKind::KwFor: return "'for'";
        case TokenKind::KwIn: return "'in'";
        case TokenKind::KwWhile: return "'while'";
        case TokenKind::KwReturn: return "'return'";
        case TokenKind::KwTrue: return "'true'";
        case TokenKind::KwFalse: return "'false'";
        case TokenKind::KwNull: return "'null'";
        case TokenKind::KwAttr: return "'attr'";
        case TokenKind::KwInt: return "'int'";
        case TokenKind::KwFloat: return "'float'";
        case TokenKind::KwBool: return "'bool'";
        case TokenKind::KwString: return "'string'";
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
        case TokenKind::KwVersion:
        case TokenKind::KwImport:
        case TokenKind::KwAs:
        case TokenKind::KwModel:
        case TokenKind::KwTensor:
        case TokenKind::KwOp:
        case TokenKind::KwGraph:
        case TokenKind::KwTrain:
        case TokenKind::KwInput:
        case TokenKind::KwOutput:
        case TokenKind::KwLet:
        case TokenKind::KwConst:
        case TokenKind::KwIf:
        case TokenKind::KwElse:
        case TokenKind::KwFor:
        case TokenKind::KwIn:
        case TokenKind::KwWhile:
        case TokenKind::KwReturn:
        case TokenKind::KwTrue:
        case TokenKind::KwFalse:
        case TokenKind::KwNull:
        case TokenKind::KwAttr:
        case TokenKind::KwInt:
        case TokenKind::KwFloat:
        case TokenKind::KwBool:
        case TokenKind::KwString:
            return true;
        default:
            return false;
    }
}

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
bool isOctalDigit(char c) { return c >= '0' && c <= '7'; }
int hexValue(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

const std::unordered_map<std::string, TokenKind>& keywordTable() {
    static const std::unordered_map<std::string, TokenKind> table = {
        {"version", TokenKind::KwVersion}, {"import", TokenKind::KwImport},
        {"as", TokenKind::KwAs},           {"model", TokenKind::KwModel},
        {"tensor", TokenKind::KwTensor},   {"op", TokenKind::KwOp},
        {"graph", TokenKind::KwGraph},     {"train", TokenKind::KwTrain},
        {"input", TokenKind::KwInput},     {"output", TokenKind::KwOutput},
        {"let", TokenKind::KwLet},         {"const", TokenKind::KwConst},
        {"if", TokenKind::KwIf},           {"else", TokenKind::KwElse},
        {"for", TokenKind::KwFor},         {"in", TokenKind::KwIn},
        {"while", TokenKind::KwWhile},     {"return", TokenKind::KwReturn},
        {"true", TokenKind::KwTrue},       {"false", TokenKind::KwFalse},
        {"null", TokenKind::KwNull},       {"attr", TokenKind::KwAttr},
        {"int", TokenKind::KwInt},         {"float", TokenKind::KwFloat},
        {"bool", TokenKind::KwBool},       {"string", TokenKind::KwString},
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
    } else {
        out.append("\xEF\xBF\xBD");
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
    if (c == '\n') {
        ++line_;
        column_ = 1;
    } else {
        ++column_;
    }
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

void Lexer::skipLineComment() {
    while (!atEnd() && peek() != '\n' && peek() != '\r') advance();
}

void Lexer::skipBlockComment() {
    Position start = position();
    advance(); // '/'
    advance(); // '*'
    bool closed = false;
    while (!atEnd()) {
        char c = advance();
        if (c == '*' && peek() == '/') {
            advance();
            closed = true;
            break;
        }
    }
    if (!closed) {
        diagnostics_.error("LEX005", "unterminated block comment",
                           makeSpan(start, position()), file_);
    }
}

void Lexer::emitNewlineIfNeeded(std::vector<Token>& out, Position start) {
    if (lastWasNewline_) return;
    Token nl;
    nl.kind = TokenKind::Newline;
    nl.text = "\n";
    nl.span = makeSpan(start, position());
    out.push_back(std::move(nl));
    lastWasNewline_ = true;
}

Token Lexer::lexIdentifierOrKeyword(Position begin) {
    std::string text;
    while (isIdentContinue(peek())) text.push_back(advance());
    Token tok;
    tok.text = text;
    tok.span = spanFrom(begin);
    const auto& kw = keywordTable();
    auto it = kw.find(text);
    tok.kind = it != kw.end() ? it->second : TokenKind::Identifier;
    return tok;
}

Token Lexer::lexNumber(Position begin) {
    Token tok;
    tok.kind = TokenKind::Number;
    const std::size_t rawStart = offset_;

    auto consume = [&]() { char c = advance(); return c; };

    if (peek() == '0' && (peek(1) == 'x' || peek(1) == 'X')) {
        advance();
        advance();
        std::string digits;
        while (isHexDigit(peek()) || peek() == '_') {
            char c = consume();
            if (c != '_') digits.push_back(c);
        }
        if (digits.empty()) {
            diagnostics_.error("LEX004", "malformed hexadecimal literal",
                               spanFrom(begin), file_);
        }
        if (isIdentStart(peek())) {
            diagnostics_.error("LEX004",
                               "invalid character in hexadecimal literal",
                               makeSpan(begin, position()), file_);
            while (isIdentContinue(peek())) consume();
        }
        std::uint64_t value = 0;
        bool overflow = false;
        for (char c : digits) {
            int d = hexValue(c);
            if (d < 0) continue;
            if (value > (static_cast<std::uint64_t>(
                             std::numeric_limits<std::int64_t>::max()) -
                         static_cast<std::uint64_t>(d)) /
                            16u) {
                overflow = true;
                break;
            }
            value = value * 16u + static_cast<std::uint64_t>(d);
        }
        if (overflow) {
            diagnostics_.error("LEX004",
                               "integer literal is out of range for 64 bits",
                               spanFrom(begin), file_);
        }
        tok.isFloat = false;
        tok.intValue = overflow ? 0 : static_cast<std::int64_t>(value);
        tok.text = source_.substr(rawStart, offset_ - rawStart);
        tok.span = spanFrom(begin);
        return tok;
    }

    if (peek() == '0' && (peek(1) == 'b' || peek(1) == 'B')) {
        advance();
        advance();
        std::string digits;
        bool bad = false;
        while (isDigit(peek()) || peek() == '_') {
            char c = consume();
            if (c == '_') continue;
            if (c != '0' && c != '1') bad = true;
            digits.push_back(c);
        }
        if (digits.empty()) {
            diagnostics_.error("LEX004", "malformed binary literal",
                               spanFrom(begin), file_);
        }
        if (bad) {
            diagnostics_.error("LEX004", "invalid digit in binary literal",
                               spanFrom(begin), file_);
        }
        if (isIdentStart(peek())) {
            diagnostics_.error("LEX004", "invalid character in binary literal",
                               makeSpan(begin, position()), file_);
            while (isIdentContinue(peek())) consume();
        }
        std::uint64_t value = 0;
        bool overflow = false;
        for (char c : digits) {
            if (c != '0' && c != '1') continue;
            if (value > (static_cast<std::uint64_t>(
                             std::numeric_limits<std::int64_t>::max())) /
                            2u) {
                overflow = true;
                break;
            }
            value = value * 2u + static_cast<std::uint64_t>(c - '0');
        }
        if (overflow) {
            diagnostics_.error("LEX004",
                               "integer literal is out of range for 64 bits",
                               spanFrom(begin), file_);
        }
        tok.isFloat = false;
        tok.intValue = overflow ? 0 : static_cast<std::int64_t>(value);
        tok.text = source_.substr(rawStart, offset_ - rawStart);
        tok.span = spanFrom(begin);
        return tok;
    }

    if (peek() == '0' && (peek(1) == 'o' || peek(1) == 'O')) {
        advance();
        advance();
        std::string digits;
        bool bad = false;
        while (isDigit(peek()) || peek() == '_') {
            char c = consume();
            if (c == '_') continue;
            if (!isOctalDigit(c)) bad = true;
            digits.push_back(c);
        }
        if (digits.empty()) {
            diagnostics_.error("LEX004", "malformed octal literal",
                               spanFrom(begin), file_);
        }
        if (bad) {
            diagnostics_.error("LEX004", "invalid digit in octal literal",
                               spanFrom(begin), file_);
        }
        if (isIdentStart(peek())) {
            diagnostics_.error("LEX004", "invalid character in octal literal",
                               makeSpan(begin, position()), file_);
            while (isIdentContinue(peek())) consume();
        }
        std::uint64_t value = 0;
        bool overflow = false;
        for (char c : digits) {
            if (!isOctalDigit(c)) continue;
            if (value > (static_cast<std::uint64_t>(
                             std::numeric_limits<std::int64_t>::max()) -
                         static_cast<std::uint64_t>(c - '0')) /
                            8u) {
                overflow = true;
                break;
            }
            value = value * 8u + static_cast<std::uint64_t>(c - '0');
        }
        if (overflow) {
            diagnostics_.error("LEX004",
                               "integer literal is out of range for 64 bits",
                               spanFrom(begin), file_);
        }
        tok.isFloat = false;
        tok.intValue = overflow ? 0 : static_cast<std::int64_t>(value);
        tok.text = source_.substr(rawStart, offset_ - rawStart);
        tok.span = spanFrom(begin);
        return tok;
    }

    // Decimal integer or floating point.
    std::string clean;
    while (isDigit(peek()) || peek() == '_') {
        char c = consume();
        if (c != '_') clean.push_back(c);
    }
    bool isFloat = false;
    if (peek() == '.' && isDigit(peek(1))) {
        isFloat = true;
        clean.push_back(consume());
        while (isDigit(peek()) || peek() == '_') {
            char c = consume();
            if (c != '_') clean.push_back(c);
        }
    }
    if (peek() == 'e' || peek() == 'E') {
        char n1 = peek(1);
        char n2 = peek(2);
        if (isDigit(n1) || ((n1 == '+' || n1 == '-') && isDigit(n2))) {
            isFloat = true;
            clean.push_back(consume());
            if (peek() == '+' || peek() == '-') clean.push_back(consume());
            bool any = false;
            while (isDigit(peek()) || peek() == '_') {
                char c = consume();
                if (c != '_') {
                    clean.push_back(c);
                    any = true;
                }
            }
            if (!any) {
                diagnostics_.error("LEX004", "malformed exponent in number",
                                   spanFrom(begin), file_);
            }
        }
    }
    std::string suffix;
    while (isIdentStart(peek())) suffix.push_back(consume());

    tok.text = source_.substr(rawStart, offset_ - rawStart);
    tok.suffix = suffix;
    tok.isFloat = isFloat;
    tok.span = spanFrom(begin);

    if (isFloat) {
        errno = 0;
        char* endPtr = nullptr;
        double v = std::strtod(clean.c_str(), &endPtr);
        if (endPtr == clean.c_str() || !std::isfinite(v) || errno == ERANGE) {
            diagnostics_.error("LEX004",
                               "floating point literal is out of range or malformed",
                               tok.span, file_);
            v = 0.0;
        }
        tok.floatValue = v;
        tok.intValue = 0;
    } else {
        const std::uint64_t limit = static_cast<std::uint64_t>(
            std::numeric_limits<std::int64_t>::max());
        std::uint64_t value = 0;
        bool overflow = false;
        for (char c : clean) {
            if (!isDigit(c)) continue;
            std::uint64_t d = static_cast<std::uint64_t>(c - '0');
            if (value > (limit - d) / 10u) {
                overflow = true;
                break;
            }
            value = value * 10u + d;
        }
        if (clean.empty()) {
            diagnostics_.error("LEX004", "malformed number literal", tok.span,
                               file_);
        }
        if (overflow) {
            diagnostics_.error("LEX004",
                               "integer literal is out of range for 64 bits",
                               tok.span, file_);
        }
        tok.intValue = overflow ? 0 : static_cast<std::int64_t>(value);
        tok.floatValue = 0.0;
    }
    return tok;
}

Token Lexer::lexString(Position begin) {
    Token tok;
    tok.kind = TokenKind::String;
    const std::size_t rawStart = offset_;
    char quote = advance();
    std::string decoded;
    bool terminated = false;

    while (!atEnd()) {
        char c = peek();
        if (c == '\n' || c == '\r') {
            diagnostics_.error("LEX006", "unterminated string literal (newline in string)",
                               makeSpan(begin, position()), file_);
            break;
        }
        if (c == quote) {
            advance();
            terminated = true;
            break;
        }
        if (c == '\\') {
            advance();
            if (atEnd()) {
                diagnostics_.error("LEX002", "unterminated string literal",
                                   makeSpan(begin, position()), file_);
                break;
            }
            char esc = advance();
            switch (esc) {
                case 'n': decoded.push_back('\n'); break;
                case 'r': decoded.push_back('\r'); break;
                case 't': decoded.push_back('\t'); break;
                case '\\': decoded.push_back('\\'); break;
                case '"': decoded.push_back('"'); break;
                case '\'': decoded.push_back('\''); break;
                case '0': decoded.push_back('\0'); break;
                case 'a': decoded.push_back('\a'); break;
                case 'b': decoded.push_back('\b'); break;
                case 'f': decoded.push_back('\f'); break;
                case 'v': decoded.push_back('\v'); break;
                case 'x': {
                    int value = 0;
                    int count = 0;
                    while (count < 2 && isHexDigit(peek())) {
                        value = value * 16 + hexValue(advance());
                        ++count;
                    }
                    if (count == 0) {
                        diagnostics_.error("LEX003",
                                           "invalid \\x escape: expected hex digits",
                                           makeSpan(begin, position()), file_);
                    } else {
                        decoded.push_back(static_cast<char>(value & 0xFF));
                    }
                    break;
                }
                case 'u':
                case 'U': {
                    int need = esc == 'u' ? 4 : 8;
                    unsigned int cp = 0;
                    bool ok = true;
                    for (int i = 0; i < need; ++i) {
                        if (!isHexDigit(peek())) {
                            ok = false;
                            break;
                        }
                        cp = cp * 16u + static_cast<unsigned int>(hexValue(advance()));
                    }
                    if (!ok) {
                        diagnostics_.error("LEX003",
                                           "invalid unicode escape sequence",
                                           makeSpan(begin, position()), file_);
                    } else if (cp > 0x10FFFFu || (cp >= 0xD800u && cp <= 0xDFFFu)) {
                        diagnostics_.error("LEX003",
                                           "unicode escape is out of range",
                                           makeSpan(begin, position()), file_);
                    } else {
                        appendUtf8(decoded, cp);
                    }
                    break;
                }
                default: {
                    std::string msg = "invalid escape sequence '\\";
                    msg.push_back(esc);
                    msg.push_back('\'');
                    diagnostics_.error("LEX003", msg, spanFrom(begin), file_);
                    decoded.push_back(esc);
                    break;
                }
            }
            continue;
        }
        decoded.push_back(advance());
    }

    if (!terminated && atEnd()) {
        diagnostics_.error("LEX002", "unterminated string literal",
                           makeSpan(begin, position()), file_);
    }
    tok.text = source_.substr(rawStart, offset_ - rawStart);
    tok.value = decoded;
    tok.span = spanFrom(begin);
    return tok;
}

Token Lexer::lexPunctOrOperator(Position begin) {
    Token tok;
    tok.span = spanFrom(begin);
    char c = advance();
    auto set = [&](TokenKind k) {
        tok.kind = k;
        tok.text = source_.substr(begin.offset, offset_ - begin.offset);
        tok.span = spanFrom(begin);
        return tok;
    };
    switch (c) {
        case '(':
            ++parenDepth_;
            return set(TokenKind::LParen);
        case ')':
            if (parenDepth_ > 0) --parenDepth_;
            return set(TokenKind::RParen);
        case '[':
            ++bracketDepth_;
            return set(TokenKind::LBracket);
        case ']':
            if (bracketDepth_ > 0) --bracketDepth_;
            return set(TokenKind::RBracket);
        case '{': return set(TokenKind::LBrace);
        case '}': return set(TokenKind::RBrace);
        case ',': return set(TokenKind::Comma);
        case ';': return set(TokenKind::Semicolon);
        case ':': return set(TokenKind::Colon);
        case '.': return set(TokenKind::Dot);
        case '?': return set(TokenKind::Question);
        case '@': return set(TokenKind::At);
        case '+': return set(TokenKind::Plus);
        case '*': return set(TokenKind::Star);
        case '%': return set(TokenKind::Percent);
        case '-':
            if (peek() == '>') {
                advance();
                return set(TokenKind::Arrow);
            }
            return set(TokenKind::Minus);
        case '=':
            if (peek() == '=') {
                advance();
                return set(TokenKind::EqEq);
            }
            return set(TokenKind::Assign);
        case '!':
            if (peek() == '=') {
                advance();
                return set(TokenKind::NotEq);
            }
            return set(TokenKind::Bang);
        case '<':
            if (peek() == '=') {
                advance();
                return set(TokenKind::LessEq);
            }
            return set(TokenKind::Less);
        case '>':
            if (peek() == '=') {
                advance();
                return set(TokenKind::GreaterEq);
            }
            return set(TokenKind::Greater);
        case '&':
            if (peek() == '&') {
                advance();
                return set(TokenKind::AndAnd);
            }
            diagnostics_.error("LEX001",
                               "unexpected character '&' (did you mean '&&'?)",
                               spanFrom(begin), file_);
            return set(TokenKind::Invalid);
        case '|':
            if (peek() == '|') {
                advance();
                return set(TokenKind::OrOr);
            }
            diagnostics_.error("LEX001",
                               "unexpected character '|' (did you mean '||'?)",
                               spanFrom(begin), file_);
            return set(TokenKind::Invalid);
        default: {
            std::string msg = "unexpected character '";
            if (c >= 32 && c < 127) {
                msg.push_back(c);
            } else {
                char buf[8];
                std::snprintf(buf, sizeof(buf), "\\x%02X",
                              static_cast<unsigned char>(c));
                msg += buf;
            }
            msg.push_back('\'');
            diagnostics_.error("LEX001", msg, spanFrom(begin), file_);
            return set(TokenKind::Invalid);
        }
    }
}

std::vector<Token> Lexer::tokenize() {
    std::vector<Token> out;
    lastWasNewline_ = true;
    while (!atEnd()) {
        char c = peek();
        if (c == ' ' || c == '\t' || c == '\f' || c == '\v') {
            advance();
            continue;
        }
        if (c == '\r' || c == '\n') {
            Position start = position();
            if (c == '\r') {
                ++offset_;
                if (peek() == '\n') ++offset_;
                ++line_;
                column_ = 1;
            } else {
                advance(); // '\n' updates line_ and column_
            }
            if (parenDepth_ == 0 && bracketDepth_ == 0) {
                emitNewlineIfNeeded(out, start);
            }
            continue;
        }
        if (c == '#') {
            skipLineComment();
            continue;
        }
        if (c == '/' && peek(1) == '/') {
            skipLineComment();
            continue;
        }
        if (c == '/' && peek(1) == '*') {
            Position start = position();
            std::uint32_t startLine = line_;
            skipBlockComment();
            if (line_ != startLine && parenDepth_ == 0 && bracketDepth_ == 0) {
                emitNewlineIfNeeded(out, start);
            }
            continue;
        }
        Position begin = position();
        Token tok;
        if (isIdentStart(c)) {
            tok = lexIdentifierOrKeyword(begin);
        } else if (isDigit(c) || (c == '.' && isDigit(peek(1)))) {
            tok = lexNumber(begin);
        } else if (c == '"' || c == '\'') {
            tok = lexString(begin);
        } else if (c == '/') {
            tok = lexPunctOrOperator(begin);
        } else {
            tok = lexPunctOrOperator(begin);
        }
        lastWasNewline_ = false;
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
