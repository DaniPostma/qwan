// QWAN compiler frontend — lexer for the declarative model specification
// language v2. C++17 standard library only.
#pragma once

#include "source.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

enum class TokenKind {
    Eof,
    Invalid,

    Identifier,
    Number,
    String,
    DType,

    // Reserved keywords (model-spec-language.md §1 plus v2 extensions).
    KwQms,
    KwImport,
    KwAs,
    KwModel,
    KwMeta,
    KwTokenizer,
    KwTensor,
    KwOp,
    KwGraph,
    KwInput,
    KwOutput,
    KwNode,
    KwTrain,
    KwLet,
    KwReturn,
    KwTrue,
    KwFalse,
    KwNull,
    KwZeros,
    KwOnes,
    KwConst,
    KwFile,
    KwInline,
    KwQuant,
    KwPerTensor,
    KwPerChannel,
    KwPerGroup,

    // Legacy/auxiliary keywords accepted for diagnostics and compatibility.
    KwVersion,
    KwAttr,

    // Punctuation.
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

    // Operators.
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
bool isDTypeToken(TokenKind kind);

struct Token {
    TokenKind kind = TokenKind::Eof;
    std::string text;   // raw lexeme as written in source
    std::string value;  // decoded string value (for String tokens)
    bool isFloat = false;
    std::int64_t intValue = 0;
    double floatValue = 0.0;
    Span span;

    bool is(TokenKind k) const { return kind == k; }
    bool isIdent(const char* name) const {
        return kind == TokenKind::Identifier && text == name;
    }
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

    Token lexNumber(Position begin);
    Token lexIdentifierOrKeyword(Position begin);
    Token lexString(Position begin);
    Token lexPunctOrOperator(Position begin);

    void reportError(const std::string& code, const std::string& message,
                     const Position& begin);
    void validateUtf8();

    const std::string& source_;
    std::string file_;
    DiagnosticBag& diagnostics_;
    std::size_t offset_ = 0;
    std::uint32_t line_ = 1;
    std::uint32_t column_ = 1;
    bool utf8Checked_ = false;
};

// Lexical/diagnostic codes from docs/spec/model-spec-language.md §10.3.
namespace diag {
inline const char* lexicalError() { return "QMS0001"; }
inline const char* versionError() { return "QMS0002"; }
inline const char* syntaxError() { return "QMS0003"; }
inline const char* unterminated() { return "QMS0004"; }
inline const char* importNotFound() { return "QMS0101"; }
inline const char* importCycle() { return "QMS0102"; }
inline const char* invalidImport() { return "QMS0103"; }
inline const char* duplicate() { return "QMS0104"; }
inline const char* unresolved() { return "QMS0105"; }
inline const char* typeMismatch() { return "QMS0201"; }
inline const char* invalidShape() { return "QMS0202"; }
inline const char* shapeMismatch() { return "QMS0203"; }
inline const char* unknownAttr() { return "QMS0204"; }
inline const char* missingAttr() { return "QMS0205"; }
inline const char* invalidValue() { return "QMS0206"; }
inline const char* unknownOp() { return "QMS0207"; }
inline const char* arity() { return "QMS0208"; }
inline const char* cycle() { return "QMS0209"; }
inline const char* graphStructure() { return "QMS0210"; }
inline const char* tensorError() { return "QMS0211"; }
inline const char* quantError() { return "QMS0212"; }
inline const char* constEval() { return "QMS0213"; }
inline const char* trainError() { return "QMS0301"; }
inline const char* unsupported() { return "QMS0302"; }
inline const char* limitExceeded() { return "QMS0303"; }
inline const char* ioError() { return "QMS0401"; }
inline const char* unusedDecl() { return "QMS1001"; }
inline const char* unusedInput() { return "QMS1002"; }
inline const char* unusedNode() { return "QMS1003"; }
inline const char* deadOutput() { return "QMS1004"; }
inline const char* redundantOp() { return "QMS1005"; }
inline const char* settingsWarning() { return "QMS1006"; }
} // namespace diag

} // namespace qwan::compiler::frontend
