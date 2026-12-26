// QWAN compiler frontend — lexer for the declarative model specification
// language. C++17 standard library only.
#pragma once

#include "source.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

enum class TokenKind {
    Eof,
    Invalid,
    Newline,

    Identifier,
    Number,
    String,

    // Keywords
    KwVersion,
    KwImport,
    KwAs,
    KwModel,
    KwTensor,
    KwOp,
    KwGraph,
    KwTrain,
    KwInput,
    KwOutput,
    KwLet,
    KwConst,
    KwIf,
    KwElse,
    KwFor,
    KwIn,
    KwWhile,
    KwReturn,
    KwTrue,
    KwFalse,
    KwNull,
    KwAttr,
    KwInt,
    KwFloat,
    KwBool,
    KwString,

    // Punctuation
    LParen,
    RParen,
    LBracket,
    RBracket,
    LBrace,
    RBrace,
    Comma,
    Semicolon,
    Colon,
    Dot,
    Question,
    At,
    Arrow,

    // Operators
    Plus,
    Minus,
    Star,
    Slash,
    Percent,
    Assign,
    EqEq,
    NotEq,
    Less,
    LessEq,
    Greater,
    GreaterEq,
    Bang,
    AndAnd,
    OrOr
};

const char* tokenKindName(TokenKind kind);
bool isKeywordKind(TokenKind kind);

struct Token {
    TokenKind kind = TokenKind::Eof;
    std::string text;   // raw lexeme as written in source
    std::string value;  // decoded string value (for String tokens)
    std::string suffix; // numeric unit suffix (e.g. "d", "k", "ki")
    bool isFloat = false;
    std::int64_t intValue = 0;
    double floatValue = 0.0;
    Span span;

    bool is(TokenKind k) const { return kind == k; }
};

struct LexResult {
    std::vector<Token> tokens;
    DiagnosticBag diagnostics;
};

class Lexer {
public:
    Lexer(const std::string& source, std::string fileName,
          DiagnosticBag& diagnostics);

    std::vector<Token> tokenize();

    // Convenience: tokenize and return tokens + diagnostics.
    static LexResult lex(const std::string& source, std::string fileName = {});

private:
    char peek(std::size_t lookahead = 0) const;
    bool atEnd() const;
    char advance();
    bool match(char expected);
    Position position() const { return Position{offset_, line_, column_}; }
    Span spanFrom(const Position& begin) const { return makeSpan(begin, position()); }

    void skipLineComment();
    void skipBlockComment();
    bool handleNewline(std::vector<Token>& out);
    void emitNewlineIfNeeded(std::vector<Token>& out, Position start);

    Token lexNumber(Position begin);
    Token lexIdentifierOrKeyword(Position begin);
    Token lexString(Position begin);
    Token lexPunctOrOperator(Position begin);

    void reportError(const std::string& code, const std::string& message,
                     const Position& begin);

    const std::string& source_;
    std::string file_;
    DiagnosticBag& diagnostics_;
    std::size_t offset_ = 0;
    std::uint32_t line_ = 1;
    std::uint32_t column_ = 1;
    int parenDepth_ = 0;
    int bracketDepth_ = 0;
    bool lastWasNewline_ = true;
};

} // namespace qwan::compiler::frontend
