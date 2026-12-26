#include "parser.hpp"

#include <algorithm>
#include <cctype>
#include <memory>
#include <utility>

namespace qwan::compiler::frontend {

Parser::Parser(std::vector<Token> tokens, std::string fileName,
               DiagnosticBag& diagnostics, ParserOptions options)
    : tokens_(std::move(tokens)), file_(std::move(fileName)),
      diagnostics_(diagnostics), options_(options) {
    diagnostics_.setDefaultFile(file_);
    if (tokens_.empty()) {
        Token eof;
        eof.kind = TokenKind::Eof;
        tokens_.push_back(eof);
    }
}

const Token& Parser::peek(std::size_t n) const {
    std::size_t idx = pos_ + n;
    if (idx >= tokens_.size()) return tokens_.back();
    return tokens_[idx];
}

const Token& Parser::previous() const {
    if (pos_ == 0) return tokens_.front();
    return tokens_[pos_ - 1];
}

const Token& Parser::advance() {
    if (!isAtEnd()) ++pos_;
    return previous();
}

bool Parser::check(TokenKind kind) const { return peek().kind == kind; }

bool Parser::match(TokenKind kind) {
    if (!check(kind)) return false;
    advance();
    return true;
}

bool Parser::isAtEnd() const { return peek().kind == TokenKind::Eof; }

bool Parser::expect(TokenKind kind, const std::string& what) {
    if (check(kind)) {
        advance();
        return true;
    }
    error(peek(), diag::syntaxError(),
          "expected " + what + ", found " + tokenDescription(peek()));
    return false;
}

void Parser::error(const Token& tok, const std::string& code,
                   const std::string& message, std::string hint) {
    diagnostics_.error(code, message, tok.span, file_, std::move(hint));
}

void Parser::errorAt(const Span& span, const std::string& code,
                     const std::string& message, std::string hint) {
    diagnostics_.error(code, message, span, file_, std::move(hint));
}

std::string Parser::tokenDescription(const Token& tok) const {
    if (tok.kind == TokenKind::Eof) return "end of file";
    if (!tok.text.empty()) return "'" + tok.text + "'";
    return tokenKindName(tok.kind);
}

bool Parser::checkIdentifier(bool allowDType) const {
    if (check(TokenKind::Identifier)) return true;
    return allowDType && check(TokenKind::DType);
}

bool Parser::matchIdentifier(std::string& out, bool allowDType) {
    if (!checkIdentifier(allowDType)) return false;
    out = advance().text;
    return true;
}

std::string Parser::expectIdentifierText(const std::string& what,
                                         bool allowDType) {
    if (checkIdentifier(allowDType)) return advance().text;
    error(peek(), diag::syntaxError(),
          "expected " + what + ", found " + tokenDescription(peek()));
    return std::string();
}

void Parser::countNode(const Span& span) {
    ++nodeCount_;
    if (nodeCount_ > options_.maxAstNodes && !nodeLimitReported_) {
        nodeLimitReported_ = true;
        errorAt(span, diag::limitExceeded(),
                "maximum AST node count exceeded");
    }
}

void Parser::skipBalanced(TokenKind open, TokenKind close) {
    if (!check(open)) return;
    int depth = 0;
    while (!isAtEnd()) {
        if (check(open)) {
            ++depth;
            advance();
        } else if (check(close)) {
            advance();
            --depth;
            if (depth <= 0) return;
        } else {
            advance();
        }
    }
}

void Parser::synchronizeTopLevel() {
    while (!isAtEnd()) {
        switch (peek().kind) {
            case TokenKind::KwImport:
            case TokenKind::KwModel:
            case TokenKind::KwQms:
            case TokenKind::KwOp:
            case TokenKind::KwTensor:
            case TokenKind::KwMeta:
            case TokenKind::KwTokenizer:
            case TokenKind::KwGraph:
            case TokenKind::KwTrain:
                return;
            default:
                advance();
                break;
        }
    }
}

void Parser::synchronizeModelItem() {
    if (check(TokenKind::LBrace)) {
        skipBalanced(TokenKind::LBrace, TokenKind::RBrace);
        return;
    }
    while (!isAtEnd()) {
        switch (peek().kind) {
            case TokenKind::Semicolon:
                advance();
                return;
            case TokenKind::RBrace:
                return;
            case TokenKind::KwMeta:
            case TokenKind::KwTokenizer:
            case TokenKind::KwTensor:
            case TokenKind::KwOp:
            case TokenKind::KwGraph:
            case TokenKind::KwTrain:
            case TokenKind::KwModel:
                return;
            case TokenKind::LBrace:
                skipBalanced(TokenKind::LBrace, TokenKind::RBrace);
                return;
            default:
                advance();
                break;
        }
    }
}

void Parser::synchronizeStatement() {
    if (check(TokenKind::LBrace)) {
        skipBalanced(TokenKind::LBrace, TokenKind::RBrace);
        return;
    }
    while (!isAtEnd()) {
        if (check(TokenKind::Semicolon)) {
            advance();
            return;
        }
        if (check(TokenKind::RBrace)) return;
        if (check(TokenKind::KwLet) || check(TokenKind::KwReturn)) return;
        advance();
    }
}

// ---- literal helpers ------------------------------------------------------

ExprPtr Parser::parseLiteralExpr() { return parseExpression(); }
ExprPtr Parser::parseConstOrLiteralExpr() { return parseExpression(); }

// ---- top level ------------------------------------------------------------

void Parser::parseVersionDirective(Program& program) {
    Token start = advance(); // 'qms'
    Span directiveSpan = start.span;
    std::string spelling;
    if (!check(TokenKind::Number)) {
        error(peek(), diag::versionError(),
              "expected version number after 'qms', found " +
                  tokenDescription(peek()),
              "the v2 version directive is: qms 2.0;");
        program.versionSpan = start.span;
        program.hasVersion = true;
        return;
    }
    Token num = advance();
    spelling = num.text;
    directiveSpan = Span::merge(directiveSpan, num.span);
    if (!num.isFloat) {
        error(num, diag::versionError(),
              "version must be written as MAJOR.MINOR (for example 2.0)");
    } else {
        // Source spelling must be digits '.' digits with no exponent/dot lead.
        bool shapeOk = !spelling.empty();
        std::size_t dot = spelling.find('.');
        if (dot == std::string::npos || dot == 0 ||
            dot + 1 >= spelling.size() || spelling.find('.', dot + 1) != std::string::npos) {
            shapeOk = false;
        }
        if (shapeOk) {
            for (std::size_t i = 0; i < spelling.size(); ++i) {
                if (i == dot) continue;
                if (!std::isdigit(static_cast<unsigned char>(spelling[i]))) {
                    shapeOk = false;
                    break;
                }
            }
        }
        if (!shapeOk) {
            error(num, diag::versionError(),
                  "version spelling '" + spelling +
                      "' is malformed; expected MAJOR.MINOR such as 2.0");
        } else if (spelling != "2.0") {
            error(num, diag::versionError(),
                  "unsupported model spec version '" + spelling +
                      "' (this compiler supports 2.0)",
                  "only qms 2.0; is accepted in v2.0 strict mode");
        }
        program.version = spelling;
    }
    if (match(TokenKind::Semicolon)) {
        directiveSpan = Span::merge(directiveSpan, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after version directive, found " +
                  tokenDescription(peek()));
    }
    program.hasVersion = true;
    program.versionSpan = directiveSpan;
}

ImportDecl Parser::parseImport() {
    Token start = advance(); // 'import'
    ImportDecl decl;
    if (check(TokenKind::String)) {
        Token pathTok = advance();
        decl.path = pathTok.value;
        decl.span = Span::merge(start.span, pathTok.span);
        if (decl.path.empty()) {
            error(pathTok, diag::invalidImport(), "import path must not be empty");
        }
        for (char c : decl.path) {
            if (c == '\0') {
                error(pathTok, diag::invalidImport(),
                      "import path must not contain NUL bytes");
                break;
            }
        }
    } else {
        error(peek(), diag::syntaxError(),
              "expected import path string, found " + tokenDescription(peek()));
        decl.span = start.span;
    }
    if (match(TokenKind::KwAs)) {
        decl.hasAlias = true;
        decl.alias = expectIdentifierText("import alias");
        if (!decl.alias.empty() && decl.path.find('\0') == std::string::npos) {
            // alias validation happens in the semantic pass
        }
    } else if (check(TokenKind::Identifier)) {
        error(peek(), diag::syntaxError(),
              "expected 'as' before import alias, found " +
                  tokenDescription(peek()));
        decl.hasAlias = true;
        decl.alias = advance().text;
    }
    if (match(TokenKind::Semicolon)) {
        decl.span = Span::merge(decl.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after import, found " + tokenDescription(peek()));
        if (check(TokenKind::String) || check(TokenKind::Identifier)) advance();
    }
    return decl;
}

Program Parser::parseProgram() {
    Program program;
    if (check(TokenKind::KwQms)) {
        parseVersionDirective(program);
    } else {
        error(peek(), diag::versionError(),
              "missing version directive; expected 'qms 2.0;' as the first token");
        program.versionSpan = peek().span;
    }

    bool seenModel = false;
    while (!isAtEnd()) {
        if (check(TokenKind::Semicolon)) {
            advance();
            continue;
        }
        if (check(TokenKind::KwQms)) {
            error(peek(), diag::syntaxError(),
                  "duplicate version directive; 'qms' may appear only once at the start of a file",
                  "remove the extra version directive");
            advance();
            // Skip the malformed directive up to a semicolon.
            while (!isAtEnd() && !check(TokenKind::Semicolon) &&
                   !check(TokenKind::KwModel) && !check(TokenKind::KwImport)) {
                advance();
            }
            match(TokenKind::Semicolon);
            continue;
        }
        if (check(TokenKind::KwImport)) {
            std::size_t before = pos_;
            ImportDecl imp = parseImport();
            if (seenModel) {
                errorAt(imp.span, diag::syntaxError(),
                        "imports must appear before model declarations",
                        "move the import statement above the first model");
            }
            program.imports.push_back(std::move(imp));
            if (pos_ == before && !isAtEnd()) advance();
            continue;
        }
        if (check(TokenKind::KwModel)) {
            seenModel = true;
            std::size_t before = pos_;
            ModelDecl model = parseModel();
            program.models.push_back(std::move(model));
            if (pos_ == before && !isAtEnd()) advance();
            continue;
        }
        if (check(TokenKind::KwOp)) {
            if (options_.allowTopLevelOps) {
                std::size_t before = pos_;
                OpDecl op = parseOp();
                program.ops.push_back(std::move(op));
                if (pos_ == before && !isAtEnd()) advance();
                continue;
            }
        }
        error(peek(), diag::syntaxError(),
              "expected 'model' or 'import' at top level, found " +
                  tokenDescription(peek()));
        advance();
        synchronizeTopLevel();
    }

    if (!program.models.empty()) {
        program.span = Span::merge(program.models.front().span,
                                   program.models.back().span);
    } else if (program.hasVersion) {
        program.span = program.versionSpan;
    }
    return program;
}

ModelDecl Parser::parseModel() {
    Token start = advance(); // 'model'
    ModelDecl model;
    model.span = start.span;
    model.name = expectIdentifierText("model name");
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' after model name, found " + tokenDescription(peek()));
        if (!check(TokenKind::RBrace) && !isAtEnd()) {
            synchronizeModelItem();
        }
        return model;
    }
    ModelDecl body = parseModelBody(model.name, start.span);
    return body;
}

ModelDecl Parser::parseModelBody(const std::string& name, const Span& start) {
    ModelDecl model;
    model.name = name;
    model.span = start;
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        if (check(TokenKind::KwMeta)) {
            Token kw = advance();
            std::vector<MetaEntry> entries;
            parseMetaOrTokenizerBlock(entries, "meta", kw.span);
            if (model.hasMeta) {
                errorAt(kw.span, diag::duplicate(),
                        "model '" + name + "' declares more than one meta block");
            } else {
                model.hasMeta = true;
                model.meta = std::move(entries);
            }
        } else if (check(TokenKind::KwTokenizer)) {
            Token kw = advance();
            std::vector<MetaEntry> entries;
            parseMetaOrTokenizerBlock(entries, "tokenizer", kw.span);
            if (model.hasTokenizer) {
                errorAt(kw.span, diag::duplicate(),
                        "model '" + name +
                            "' declares more than one tokenizer block");
            } else {
                model.hasTokenizer = true;
                model.tokenizer = std::move(entries);
            }
        } else if (check(TokenKind::KwTensor)) {
            model.tensors.push_back(parseTensor());
        } else if (check(TokenKind::KwOp)) {
            model.ops.push_back(parseOp());
        } else if (check(TokenKind::KwGraph)) {
            model.graphs.push_back(parseGraph());
        } else if (check(TokenKind::KwTrain)) {
            Token kw = advance();
            TrainDecl train = parseTrain();
            if (model.hasTrain) {
                errorAt(kw.span, diag::duplicate(),
                        "model '" + name +
                            "' declares more than one train block");
            } else {
                model.hasTrain = true;
                model.train = std::move(train);
            }
        } else if (check(TokenKind::Identifier)) {
            Token kw = advance();
            ConfigBlockKind kind = extensionKindFor(kw.text);
            if (kind == ConfigBlockKind::Other) {
                error(kw, diag::syntaxError(),
                      "unknown model item '" + kw.text + "'");
                synchronizeModelItem();
            } else {
                model.configs.push_back(
                    parseConfigBlock(kind, kw.text, true));
            }
        } else if (check(TokenKind::Semicolon)) {
            advance();
        } else {
            error(peek(), diag::syntaxError(),
                  "expected model declaration, found " + tokenDescription(peek()));
            advance();
            synchronizeModelItem();
        }
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (match(TokenKind::RBrace)) {
        model.span = Span::merge(start, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected '}' to close model '" + name + "', found " +
                  tokenDescription(peek()));
        model.span = Span::merge(start, previous().span);
    }
    return model;
}

void Parser::parseMetaOrTokenizerBlock(std::vector<MetaEntry>& entries,
                                       const std::string& owner,
                                       const Span& /*start*/) {
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' after '" + owner + "', found " +
                  tokenDescription(peek()));
        return;
    }
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        MetaEntry entry = parseMetaEntry(owner);
        if (!entry.key.empty()) entries.push_back(std::move(entry));
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (!match(TokenKind::RBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '}' to close '" + owner + "' block, found " +
                  tokenDescription(peek()));
    }
}

MetaEntry Parser::parseMetaEntry(const std::string& owner) {
    MetaEntry entry;
    if (!checkIdentifier(true)) {
        error(peek(), diag::syntaxError(),
              "expected key in '" + owner + "' block, found " +
                  tokenDescription(peek()));
        if (!check(TokenKind::RBrace)) advance();
        return entry;
    }
    Token key = advance();
    entry.key = key.text;
    entry.span = key.span;
    if (!expect(TokenKind::Assign, "'=' after key '" + key.text + "'")) {
        synchronizeStatement();
        return entry;
    }
    entry.value = parseExpression();
    if (match(TokenKind::Semicolon)) {
        entry.span = Span::merge(key.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after '" + owner + "' entry '" + key.text +
                  "', found " + tokenDescription(peek()));
        synchronizeStatement();
        if (!entry.span.empty()) entry.span = Span::merge(entry.span, previous().span);
    }
    return entry;
}

// ---- types and tensors ----------------------------------------------------

ExprPtr Parser::parseDim() {
    if (check(TokenKind::Question)) {
        Token q = advance();
        return makeWildcardExpr(q.span);
    }
    return parseExpression();
}

TypeExpr Parser::parseTypeExpr() {
    TypeExpr type;
    if (check(TokenKind::DType)) {
        Token tok = advance();
        type.dtype = tok.text;
        type.span = tok.span;
    } else if (check(TokenKind::Identifier)) {
        // Accept an identifier as a dtype spelling so the semantic pass can
        // produce an unsupported-dtype diagnostic instead of cascading.
        Token tok = advance();
        type.dtype = tok.text;
        type.span = tok.span;
        error(tok, diag::syntaxError(),
              "expected dtype, found identifier '" + tok.text + "'");
    } else {
        error(peek(), diag::syntaxError(),
              "expected dtype, found " + tokenDescription(peek()));
        type.span = peek().span;
        return type;
    }
    if (!match(TokenKind::LBracket)) {
        error(peek(), diag::syntaxError(),
              "expected '[' after dtype '" + type.dtype + "', found " +
                  tokenDescription(peek()));
        type.span = Span::merge(type.span, previous().span);
        return type;
    }
    while (!isAtEnd() && !check(TokenKind::RBracket)) {
        std::size_t before = pos_;
        type.dims.push_back(parseDim());
        if (match(TokenKind::Comma)) continue;
        (void)before;
        break;
    }
    if (match(TokenKind::RBracket)) {
        type.span = Span::merge(type.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ']' to close type, found " + tokenDescription(peek()));
        type.span = Span::merge(type.span, previous().span);
    }
    return type;
}

void Parser::parseNamedInitArgs(std::vector<CallArg>& out) {
    while (!isAtEnd() && !check(TokenKind::RParen)) {
        std::size_t before = pos_;
        CallArg arg;
        if (checkIdentifier(true) && peek(1).kind == TokenKind::Assign) {
            Token key = advance();
            arg.name = key.text;
            arg.span = key.span;
            advance(); // '='
            arg.value = parseExpression();
            if (arg.value) {
                arg.span = Span::merge(arg.span, arg.value->span);
            }
        } else {
            // Positional argument, normally the file path string.
            arg.value = parseExpression();
            arg.span = arg.value ? arg.value->span : peek().span;
            if (!arg.value || arg.value->kind == Expr::Kind::Error) {
                if (!check(TokenKind::Comma) && !check(TokenKind::RParen) &&
                    !isAtEnd()) {
                    advance();
                }
            }
        }
        out.push_back(std::move(arg));
        if (match(TokenKind::Comma)) {
            if (check(TokenKind::RParen)) break;
            continue;
        }
        if (pos_ == before) advance();
        break;
    }
}

void Parser::parseInlineElements(std::vector<ExprPtr>& out) {
    while (!isAtEnd() && !check(TokenKind::RBracket)) {
        std::size_t before = pos_;
        out.push_back(parseExpression());
        if (match(TokenKind::Comma)) {
            if (check(TokenKind::RBracket)) break;
            continue;
        }
        break;
        (void)before;
    }
}

TensorInit Parser::parseTensorInit() {
    TensorInit init;
    if (check(TokenKind::KwZeros)) {
        Token kw = advance();
        init.kind = TensorInit::Kind::Zeros;
        init.span = kw.span;
        expect(TokenKind::LParen, "'(' after 'zeros'");
        if (expect(TokenKind::RParen, "')' after 'zeros('")) {
            init.span = Span::merge(init.span, previous().span);
        }
    } else if (check(TokenKind::KwOnes)) {
        Token kw = advance();
        init.kind = TensorInit::Kind::Ones;
        init.span = kw.span;
        expect(TokenKind::LParen, "'(' after 'ones'");
        if (expect(TokenKind::RParen, "')' after 'ones('")) {
            init.span = Span::merge(init.span, previous().span);
        }
    } else if (check(TokenKind::KwConst)) {
        Token kw = advance();
        init.kind = TensorInit::Kind::Const;
        init.span = kw.span;
        expect(TokenKind::LParen, "'(' after 'const'");
        init.literal = parseExpression();
        if (match(TokenKind::RParen)) {
            init.span = Span::merge(init.span, previous().span);
        } else {
            error(peek(), diag::syntaxError(),
                  "expected ')' to close const initializer, found " +
                      tokenDescription(peek()));
            synchronizeStatement();
        }
    } else if (check(TokenKind::KwFile)) {
        Token kw = advance();
        init.kind = TensorInit::Kind::File;
        init.span = kw.span;
        if (expect(TokenKind::LParen, "'(' after 'file'")) {
            parseNamedInitArgs(init.args);
            if (match(TokenKind::RParen)) {
                init.span = Span::merge(init.span, previous().span);
            } else {
                error(peek(), diag::syntaxError(),
                      "expected ')' to close file initializer, found " +
                          tokenDescription(peek()));
                synchronizeStatement();
            }
        }
    } else if (check(TokenKind::KwInline)) {
        Token kw = advance();
        init.kind = TensorInit::Kind::Inline;
        init.span = kw.span;
        if (expect(TokenKind::LBracket, "'[' after 'inline'")) {
            parseInlineElements(init.elements);
            if (match(TokenKind::RBracket)) {
                init.span = Span::merge(init.span, previous().span);
            } else {
                error(peek(), diag::syntaxError(),
                      "expected ']' to close inline initializer, found " +
                          tokenDescription(peek()));
                synchronizeStatement();
            }
        }
    } else {
        error(peek(), diag::syntaxError(),
              "expected tensor initializer (zeros, ones, const, file, inline), found " +
                  tokenDescription(peek()));
        init.kind = TensorInit::Kind::Error;
        init.span = peek().span;
    }
    return init;
}

QuantData Parser::parseQuantData() {
    QuantData data;
    if (check(TokenKind::KwConst)) {
        Token kw = advance();
        data.kind = QuantData::Kind::Const;
        data.span = kw.span;
        expect(TokenKind::LParen, "'(' after 'const'");
        data.literal = parseExpression();
        if (match(TokenKind::RParen)) {
            data.span = Span::merge(data.span, previous().span);
        } else {
            error(peek(), diag::syntaxError(),
                  "expected ')' to close quant const data, found " +
                      tokenDescription(peek()));
            synchronizeStatement();
        }
    } else if (check(TokenKind::KwInline)) {
        Token kw = advance();
        data.kind = QuantData::Kind::Inline;
        data.span = kw.span;
        if (expect(TokenKind::LBracket, "'[' after 'inline'")) {
            parseInlineElements(data.elements);
            if (match(TokenKind::RBracket)) {
                data.span = Span::merge(data.span, previous().span);
            } else {
                error(peek(), diag::syntaxError(),
                      "expected ']' to close quant inline data, found " +
                          tokenDescription(peek()));
                synchronizeStatement();
            }
        }
    } else if (check(TokenKind::KwFile)) {
        Token kw = advance();
        data.kind = QuantData::Kind::File;
        data.span = kw.span;
        if (expect(TokenKind::LParen, "'(' after 'file'")) {
            parseNamedInitArgs(data.args);
            if (match(TokenKind::RParen)) {
                data.span = Span::merge(data.span, previous().span);
            } else {
                error(peek(), diag::syntaxError(),
                      "expected ')' to close quant file data, found " +
                          tokenDescription(peek()));
                synchronizeStatement();
            }
        }
    } else {
        error(peek(), diag::syntaxError(),
              "expected quant data initializer (const, inline, file), found " +
                  tokenDescription(peek()));
        data.kind = QuantData::Kind::None;
        data.span = peek().span;
    }
    return data;
}

QuantClause Parser::parseQuantClause() {
    QuantClause clause;
    Token kw = advance(); // 'quant'
    clause.span = kw.span;
    if (!expect(TokenKind::Assign, "'=' after 'quant'")) {
        return clause;
    }
    if (check(TokenKind::KwPerTensor)) {
        clause.spec.scheme = QuantSpec::Scheme::PerTensor;
        clause.spec.span = advance().span;
    } else if (check(TokenKind::KwPerChannel)) {
        Token tok = advance();
        clause.spec.scheme = QuantSpec::Scheme::PerChannel;
        clause.spec.span = tok.span;
        if (expect(TokenKind::LParen, "'(' after per_channel")) {
            parseNamedInitArgs(clause.spec.args);
            if (match(TokenKind::RParen)) {
                clause.spec.span = Span::merge(clause.spec.span, previous().span);
            } else {
                error(peek(), diag::syntaxError(),
                      "expected ')' after per_channel arguments, found " +
                          tokenDescription(peek()));
            }
        }
    } else if (check(TokenKind::KwPerGroup)) {
        Token tok = advance();
        clause.spec.scheme = QuantSpec::Scheme::PerGroup;
        clause.spec.span = tok.span;
        if (expect(TokenKind::LParen, "'(' after per_group")) {
            parseNamedInitArgs(clause.spec.args);
            if (match(TokenKind::RParen)) {
                clause.spec.span = Span::merge(clause.spec.span, previous().span);
            } else {
                error(peek(), diag::syntaxError(),
                      "expected ')' after per_group arguments, found " +
                          tokenDescription(peek()));
            }
        }
    } else {
        error(peek(), diag::syntaxError(),
              "expected quantization scheme (per_tensor, per_channel, per_group), found " +
                  tokenDescription(peek()));
    }
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' for quantization data, found " +
                  tokenDescription(peek()));
        return clause;
    }
    bool sawScales = false;
    bool sawZeros = false;
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        if (!checkIdentifier(true)) {
            error(peek(), diag::syntaxError(),
                  "expected 'scales' or 'zero_points', found " +
                      tokenDescription(peek()));
            if (!check(TokenKind::RBrace)) advance();
            continue;
        }
        Token key = advance();
        if (!expect(TokenKind::Assign, "'=' after quant key '" + key.text + "'")) {
            synchronizeStatement();
            continue;
        }
        QuantData data = parseQuantData();
        expect(TokenKind::Semicolon, "';' after quant data");
        if (key.text == "scales") {
            if (sawScales) {
                error(key, diag::duplicate(),
                      "duplicate 'scales' entry in quant clause");
            }
            sawScales = true;
            clause.scales = std::move(data);
        } else if (key.text == "zero_points") {
            if (sawZeros) {
                error(key, diag::duplicate(),
                      "duplicate 'zero_points' entry in quant clause");
            }
            sawZeros = true;
            clause.zeroPoints = std::move(data);
        } else {
            error(key, diag::unknownAttr(),
                  "unknown quant key '" + key.text + "'",
                  "valid keys are: scales, zero_points");
        }
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (match(TokenKind::RBrace)) {
        clause.span = Span::merge(clause.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected '}' to close quant clause, found " +
                  tokenDescription(peek()));
    }
    if (!sawScales) {
        errorAt(clause.span, diag::missingAttr(),
                "quant clause is missing required 'scales'");
    }
    if (!sawZeros) {
        errorAt(clause.span, diag::missingAttr(),
                "quant clause is missing required 'zero_points'");
    }
    return clause;
}

void Parser::parseOptionalTensorAttributes(TensorDecl& decl) {
    if (check(TokenKind::LBrace)) {
        parseAttributeBlock(decl.attributes, "tensor '" + decl.name + "'");
    }
}

TensorDecl Parser::parseTensor() {
    Token start = advance(); // 'tensor'
    TensorDecl decl;
    decl.span = start.span;
    decl.name = expectIdentifierText("tensor name");
    if (!expect(TokenKind::Colon, "':' after tensor name '" + decl.name + "'")) {
        synchronizeModelItem();
        return decl;
    }
    decl.type = parseTypeExpr();
    if (!expect(TokenKind::Assign,
                "'=' before tensor initializer for '" + decl.name + "'")) {
        synchronizeModelItem();
        return decl;
    }
    decl.init = parseTensorInit();
    if (check(TokenKind::KwQuant)) {
        decl.hasQuant = true;
        decl.quant = parseQuantClause();
    }
    parseOptionalTensorAttributes(decl);
    if (match(TokenKind::Semicolon)) {
        decl.span = Span::merge(start.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after tensor declaration '" + decl.name +
                  "', found " + tokenDescription(peek()));
        synchronizeModelItem();
        if (!previous().span.empty()) {
            decl.span = Span::merge(start.span, previous().span);
        }
    }
    return decl;
}

// ---- ops ------------------------------------------------------------------

OpDecl Parser::parseOp() {
    Token start = advance(); // 'op'
    return parseOpAfterKeyword(start);
}

OpDecl Parser::parseOpAfterKeyword(const Token& start) {
    OpDecl op;
    op.span = start.span;
    op.name = expectIdentifierText("op name");
    if (!expect(TokenKind::LParen, "'(' after op name '" + op.name + "'")) {
        synchronizeModelItem();
        return op;
    }
    while (!isAtEnd() && !check(TokenKind::RParen)) {
        std::size_t before = pos_;
        OpParam param;
        param.span = peek().span;
        param.name = expectIdentifierText("parameter name");
        if (param.name.empty()) {
            if (!check(TokenKind::RParen)) advance();
            continue;
        }
        if (!expect(TokenKind::Colon, "':' after parameter '" + param.name + "'")) {
            if (!check(TokenKind::Comma) && !check(TokenKind::RParen)) advance();
        } else {
            param.type = parseTypeExpr();
            param.span = Span::merge(param.span, param.type.span);
        }
        op.params.push_back(std::move(param));
        if (match(TokenKind::Comma)) {
            if (check(TokenKind::RParen)) break;
            continue;
        }
        if (pos_ == before) advance();
        break;
    }
    if (!expect(TokenKind::RParen, "')' after op parameters")) {
        // continue attempting the return type
    }
    if (!expect(TokenKind::Arrow, "'->' before op return type")) {
        synchronizeModelItem();
        return op;
    }
    op.returnType = parseTypeExpr();
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' for op body, found " + tokenDescription(peek()));
        synchronizeModelItem();
        return op;
    }
    parseOpBody(op);
    if (match(TokenKind::RBrace)) {
        op.span = Span::merge(start.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected '}' to close op '" + op.name + "', found " +
                  tokenDescription(peek()));
    }
    return op;
}

void Parser::parseOpBody(OpDecl& op) {
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        StmtPtr stmt = parseOpStatement();
        if (stmt) op.body.push_back(std::move(stmt));
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
}

StmtPtr Parser::parseOpStatement() {
    auto stmt = std::make_shared<Stmt>();
    if (check(TokenKind::KwLet)) {
        Token start = advance();
        stmt->kind = Stmt::Kind::Let;
        stmt->span = start.span;
        stmt->name = expectIdentifierText("local variable name after 'let'");
        if (!expect(TokenKind::Assign, "'=' in let statement")) {
            synchronizeStatement();
            return stmt;
        }
        stmt->expr = parseExpression();
        if (match(TokenKind::Semicolon)) {
            stmt->span = Span::merge(start.span, previous().span);
        } else {
            error(peek(), diag::syntaxError(),
                  "expected ';' after let statement, found " +
                      tokenDescription(peek()));
            synchronizeStatement();
        }
        return stmt;
    }
    if (check(TokenKind::KwReturn)) {
        Token start = advance();
        stmt->kind = Stmt::Kind::Return;
        stmt->span = start.span;
        stmt->expr = parseExpression();
        if (match(TokenKind::Semicolon)) {
            stmt->span = Span::merge(start.span, previous().span);
        } else {
            error(peek(), diag::syntaxError(),
                  "expected ';' after return statement, found " +
                      tokenDescription(peek()));
            synchronizeStatement();
        }
        return stmt;
    }
    error(peek(), diag::syntaxError(),
          "expected 'let' or 'return' in op body, found " +
              tokenDescription(peek()));
    stmt->kind = Stmt::Kind::Error;
    stmt->span = peek().span;
    advance();
    synchronizeStatement();
    return stmt;
}

// ---- graphs ---------------------------------------------------------------

GraphDecl Parser::parseGraph() {
    Token start = advance(); // 'graph'
    GraphDecl graph;
    graph.span = start.span;
    graph.name = expectIdentifierText("graph name");
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' after graph name '" + graph.name + "', found " +
                  tokenDescription(peek()));
        synchronizeModelItem();
        return graph;
    }
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        if (check(TokenKind::KwInput)) {
            graph.ios.push_back(parseGraphInput());
        } else if (check(TokenKind::KwOutput)) {
            graph.ios.push_back(parseGraphOutput());
        } else if (check(TokenKind::KwNode)) {
            graph.nodes.push_back(parseGraphNode());
        } else if (check(TokenKind::Semicolon)) {
            advance();
        } else {
            error(peek(), diag::syntaxError(),
                  "expected graph item (input, output, node), found " +
                      tokenDescription(peek()));
            advance();
            synchronizeModelItem();
        }
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (match(TokenKind::RBrace)) {
        graph.span = Span::merge(start.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected '}' to close graph '" + graph.name + "', found " +
                  tokenDescription(peek()));
    }
    return graph;
}

GraphIO Parser::parseGraphInput() {
    Token start = advance(); // 'input'
    GraphIO io;
    io.direction = GraphIO::Direction::Input;
    io.span = start.span;
    io.name = expectIdentifierText("input name");
    if (!expect(TokenKind::Colon, "':' after input name '" + io.name + "'")) {
        synchronizeModelItem();
        return io;
    }
    io.type = parseTypeExpr();
    io.span = Span::merge(start.span, io.type.span);
    if (match(TokenKind::Semicolon)) {
        io.span = Span::merge(start.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after input declaration '" + io.name + "', found " +
                  tokenDescription(peek()));
        synchronizeModelItem();
    }
    return io;
}

GraphIO Parser::parseGraphOutput() {
    Token start = advance(); // 'output'
    GraphIO io;
    io.direction = GraphIO::Direction::Output;
    io.span = start.span;
    io.name = expectIdentifierText("output name");
    if (!expect(TokenKind::Assign, "'=' after output name '" + io.name + "'")) {
        synchronizeModelItem();
        return io;
    }
    io.source = parseExpression();
    if (io.source) io.span = Span::merge(io.span, io.source->span);
    if (match(TokenKind::Semicolon)) {
        io.span = Span::merge(start.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after output declaration '" + io.name + "', found " +
                  tokenDescription(peek()));
        synchronizeModelItem();
    }
    return io;
}

GraphNode Parser::parseGraphNode() {
    Token start = advance(); // 'node'
    GraphNode node;
    node.span = start.span;
    while (!isAtEnd()) {
        if (!checkIdentifier()) {
            error(peek(), diag::syntaxError(),
                  "expected node output name, found " + tokenDescription(peek()));
            break;
        }
        Token id = advance();
        node.lhs.push_back(id.text);
        node.lhsSpans.push_back(id.span);
        if (match(TokenKind::Comma)) continue;
        break;
    }
    if (!expect(TokenKind::Assign,
                "'=' after node output name(s)")) {
        synchronizeModelItem();
        return node;
    }
    node.value = parseExpression();
    if (node.value) node.span = Span::merge(node.span, node.value->span);
    if (match(TokenKind::Semicolon)) {
        node.span = Span::merge(start.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after node declaration, found " +
                  tokenDescription(peek()));
        synchronizeModelItem();
    }
    return node;
}

// ---- train ----------------------------------------------------------------

TrainDecl Parser::parseTrain() {
    TrainDecl train;
    train.span = previous().span; // 'train' token consumed by caller
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' after 'train', found " + tokenDescription(peek()));
        return train;
    }
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        TrainEntry entry = parseTrainEntry();
        if (!entry.key.empty()) train.entries.push_back(std::move(entry));
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (match(TokenKind::RBrace)) {
        train.span = Span::merge(train.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected '}' to close train block, found " +
                  tokenDescription(peek()));
    }
    return train;
}

TrainEntry Parser::parseTrainEntry() {
    TrainEntry entry;
    if (!checkIdentifier(true)) {
        error(peek(), diag::syntaxError(),
              "expected train key, found " + tokenDescription(peek()));
        if (!check(TokenKind::RBrace)) advance();
        return entry;
    }
    Token key = advance();
    entry.key = key.text;
    entry.span = key.span;
    if (!expect(TokenKind::Assign, "'=' after train key '" + key.text + "'")) {
        synchronizeStatement();
        return entry;
    }
    entry.value = parseTrainValue();
    if (match(TokenKind::Semicolon)) {
        entry.span = Span::merge(key.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected ';' after train entry '" + key.text + "', found " +
                  tokenDescription(peek()));
        synchronizeStatement();
    }
    return entry;
}

ExprPtr Parser::parseTrainValue() {
    if (check(TokenKind::Identifier) &&
        peek(1).kind == TokenKind::LBrace) {
        Token callee = advance();
        auto call = std::make_shared<Expr>();
        call->kind = Expr::Kind::Call;
        call->hasParenArgs = false;
        call->hasAttrBlock = true;
        call->base = makeIdentExpr(callee.text, callee.span);
        call->name = callee.text;
        call->text = callee.text;
        call->span = callee.span;
        parseAttributeBlock(call->attributes, "optimizer");
        call->span = Span::merge(callee.span, previous().span);
        countNode(call->span);
        return call;
    }
    return parseExpression();
}

// ---- extension config blocks ---------------------------------------------

ConfigBlockKind Parser::extensionKindFor(const std::string& word) const {
    if (word == "moe" || word == "mixture_of_experts" ||
        word == "sparsity_moe") {
        return ConfigBlockKind::MoE;
    }
    if (word == "sparse" || word == "sparsity") {
        return ConfigBlockKind::Sparse;
    }
    if (word == "adapter") return ConfigBlockKind::Adapter;
    if (word == "adapters") return ConfigBlockKind::Adapters;
    if (word == "reasoning" || word == "reasoning_config" ||
        word == "latent_reasoning") {
        return ConfigBlockKind::Reasoning;
    }
    if (word == "quantization_plan" || word == "quant_plan" ||
        word == "quantization" || word == "quant_plans") {
        return ConfigBlockKind::QuantizationPlan;
    }
    if (word == "fast_weight" || word == "fast_weights" ||
        word == "fast_weight_config") {
        return ConfigBlockKind::FastWeights;
    }
    if (word == "training" || word == "train_config") {
        return ConfigBlockKind::Training;
    }
    if (word == "settings" || word == "config" || word == "qwan_settings") {
        return ConfigBlockKind::Settings;
    }
    return ConfigBlockKind::Other;
}

void Parser::parseAttributeBlock(std::vector<Attribute>& out,
                                 const std::string& owner) {
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' for attribute block, found " +
                  tokenDescription(peek()));
        return;
    }
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        if (!checkIdentifier(true)) {
            error(peek(), diag::syntaxError(),
                  "expected attribute name in " + owner + ", found " +
                      tokenDescription(peek()));
            if (!check(TokenKind::RBrace)) advance();
            continue;
        }
        Token key = advance();
        Attribute attr;
        attr.name = key.text;
        attr.span = key.span;
        if (!expect(TokenKind::Assign,
                    "'=' after attribute '" + attr.name + "'")) {
            if (!check(TokenKind::RBrace)) advance();
            continue;
        }
        attr.value = parseExpression();
        if (attr.value) attr.span = Span::merge(attr.span, attr.value->span);
        if (match(TokenKind::Semicolon)) {
            attr.span = Span::merge(key.span, previous().span);
        } else {
            error(peek(), diag::syntaxError(),
                  "expected ';' after attribute '" + attr.name + "', found " +
                      tokenDescription(peek()));
            if (!check(TokenKind::RBrace)) advance();
        }
        out.push_back(std::move(attr));
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (!match(TokenKind::RBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '}' to close attribute block in " + owner + ", found " +
                  tokenDescription(peek()));
    }
}

ConfigBlock Parser::parseConfigBlock(ConfigBlockKind kind,
                                     const std::string& keyword,
                                     bool allowOptionalName) {
    ConfigBlock block;
    block.kind = kind;
    block.keyword = keyword;
    block.span = previous().span; // keyword token was just consumed
    if (allowOptionalName) {
        if (check(TokenKind::String)) {
            block.name = advance().value;
        } else if (check(TokenKind::Identifier) &&
                   peek(1).kind == TokenKind::LBrace) {
            block.name = advance().text;
        } else if (check(TokenKind::String) &&
                   peek(1).kind == TokenKind::LBrace) {
            block.name = advance().value;
        }
    }
    parseConfigBody(block);
    return block;
}

void Parser::parseConfigBody(ConfigBlock& block) {
    if (!match(TokenKind::LBrace)) {
        error(peek(), diag::syntaxError(),
              "expected '{' after '" + block.keyword + "', found " +
                  tokenDescription(peek()));
        return;
    }
    while (!isAtEnd() && !check(TokenKind::RBrace)) {
        std::size_t before = pos_;
        // Nested block: `key { ... }` or `key name { ... }`.
        if (checkIdentifier(true)) {
            Token key = peek();
            if (peek(1).kind == TokenKind::LBrace ||
                ((peek(1).kind == TokenKind::String ||
                  peek(1).kind == TokenKind::Identifier) &&
                 peek(2).kind == TokenKind::LBrace)) {
                advance();
                ConfigBlock child;
                child.keyword = key.text;
                child.kind = extensionKindFor(key.text);
                child.span = key.span;
                if (!check(TokenKind::LBrace)) {
                    Token nm = advance();
                    child.name = nm.kind == TokenKind::String ? nm.value : nm.text;
                }
                parseConfigBody(child);
                block.blocks.push_back(std::move(child));
                continue;
            }
            if (peek(1).kind == TokenKind::Assign) {
                Token keyTok = advance();
                advance(); // '='
                ConfigEntry entry;
                entry.key = keyTok.text;
                entry.span = keyTok.span;
                entry.value = parseTrainValue();
                if (entry.value) entry.span = Span::merge(entry.span, entry.value->span);
                if (match(TokenKind::Semicolon)) {
                    entry.span = Span::merge(keyTok.span, previous().span);
                } else {
                    error(peek(), diag::syntaxError(),
                          "expected ';' after setting '" + entry.key +
                              "', found " + tokenDescription(peek()));
                    synchronizeStatement();
                }
                block.entries.push_back(std::move(entry));
                if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) {
                    advance();
                }
                continue;
            }
        }
        error(peek(), diag::syntaxError(),
              "expected setting or nested block in '" + block.keyword +
                  "', found " + tokenDescription(peek()));
        advance();
        synchronizeStatement();
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) advance();
    }
    if (match(TokenKind::RBrace)) {
        block.span = Span::merge(block.span, previous().span);
    } else {
        error(peek(), diag::syntaxError(),
              "expected '}' to close '" + block.keyword + "', found " +
                  tokenDescription(peek()));
    }
}

// ---- expressions ----------------------------------------------------------

bool Parser::binaryOpFor(TokenKind kind, BinaryOp& op, int& precedence) const {
    switch (kind) {
        case TokenKind::OrOr: op = BinaryOp::Or; precedence = 2; return true;
        case TokenKind::AndAnd: op = BinaryOp::And; precedence = 3; return true;
        case TokenKind::EqEq: op = BinaryOp::Eq; precedence = 4; return true;
        case TokenKind::NotEq: op = BinaryOp::NotEq; precedence = 4; return true;
        case TokenKind::Less: op = BinaryOp::Less; precedence = 5; return true;
        case TokenKind::LessEq: op = BinaryOp::LessEq; precedence = 5; return true;
        case TokenKind::Greater: op = BinaryOp::Greater; precedence = 5; return true;
        case TokenKind::GreaterEq: op = BinaryOp::GreaterEq; precedence = 5; return true;
        case TokenKind::Plus: op = BinaryOp::Add; precedence = 6; return true;
        case TokenKind::Minus: op = BinaryOp::Sub; precedence = 6; return true;
        case TokenKind::Star: op = BinaryOp::Mul; precedence = 7; return true;
        case TokenKind::Slash: op = BinaryOp::Div; precedence = 7; return true;
        case TokenKind::Percent: op = BinaryOp::Mod; precedence = 7; return true;
        default: return false;
    }
}

ExprPtr Parser::parseExpression(int minPrecedence) {
    DepthGuard guard(*this, peek().span);
    if (depthExceeded_) {
        // Still consume one token to guarantee progress during recovery.
        ExprPtr err = makeErrorExpr(peek().span);
        if (!check(TokenKind::RParen) && !check(TokenKind::RBracket) &&
            !check(TokenKind::RBrace) && !check(TokenKind::Semicolon) &&
            !isAtEnd()) {
            advance();
        }
        return err;
    }
    ExprPtr lhs = parseUnary();
    while (!isAtEnd()) {
        if (check(TokenKind::Question) && minPrecedence <= 1) {
            Token q = advance();
            ExprPtr thenExpr = parseExpression(0);
            if (!expect(TokenKind::Colon, "':' in conditional expression")) {
                return lhs;
            }
            ExprPtr elseExpr = parseExpression(1);
            auto cond = std::make_shared<Expr>();
            cond->kind = Expr::Kind::Conditional;
            cond->lhs = lhs;
            cond->rhs = thenExpr;
            cond->third = elseExpr;
            cond->span = Span::merge(Span::merge(lhs->span, q.span),
                                     elseExpr ? elseExpr->span : q.span);
            countNode(cond->span);
            lhs = cond;
            continue;
        }
        BinaryOp op;
        int prec = 0;
        if (!binaryOpFor(peek().kind, op, prec)) break;
        if (prec < minPrecedence) break;
        Token opTok = advance();
        ExprPtr rhs = parseExpression(prec + 1);
        auto bin = std::make_shared<Expr>();
        bin->kind = Expr::Kind::Binary;
        bin->binaryOp = op;
        bin->lhs = lhs;
        bin->rhs = rhs;
        bin->span = Span::merge(lhs->span, rhs ? rhs->span : opTok.span);
        countNode(bin->span);
        lhs = bin;
    }
    return lhs;
}

ExprPtr Parser::parseUnary() {
    if (check(TokenKind::Plus) || check(TokenKind::Minus) ||
        check(TokenKind::Bang)) {
        DepthGuard guard(*this, peek().span);
        Token opTok = advance();
        ExprPtr operand = parseUnary();
        auto expr = std::make_shared<Expr>();
        expr->kind = Expr::Kind::Unary;
        if (opTok.kind == TokenKind::Plus) expr->unaryOp = UnaryOp::Pos;
        else if (opTok.kind == TokenKind::Minus) expr->unaryOp = UnaryOp::Neg;
        else expr->unaryOp = UnaryOp::Not;
        expr->lhs = operand;
        expr->span = Span::merge(opTok.span,
                                 operand ? operand->span : opTok.span);
        countNode(expr->span);
        return expr;
    }
    return parsePostfix();
}

void Parser::parseCallArgs(std::vector<CallArg>& out) {
    // '(' already consumed
    while (!isAtEnd() && !check(TokenKind::RParen)) {
        std::size_t before = pos_;
        CallArg arg;
        if (checkIdentifier(true) && peek(1).kind == TokenKind::Assign) {
            Token nameTok = advance();
            arg.name = nameTok.text;
            advance(); // '='
            arg.value = parseExpression();
            arg.span = nameTok.span;
            if (arg.value) arg.span = Span::merge(arg.span, arg.value->span);
        } else {
            arg.value = parseExpression();
            arg.span = arg.value ? arg.value->span : peek().span;
        }
        out.push_back(std::move(arg));
        if (match(TokenKind::Comma)) {
            if (check(TokenKind::RParen)) break;
            continue;
        }
        if (pos_ == before) advance();
        break;
    }
}

ExprPtr Parser::parseCallOrAttrSuffix(ExprPtr callee) {
    auto call = std::make_shared<Expr>();
    call->kind = Expr::Kind::Call;
    call->base = callee;
    if (callee && callee->kind == Expr::Kind::Ident) {
        call->name = callee->name;
        call->text = callee->name;
    } else if (callee && callee->kind == Expr::Kind::Member) {
        call->name = callee->name;
    }
    if (match(TokenKind::LParen)) {
        call->hasParenArgs = true;
        parseCallArgs(call->args);
        if (!match(TokenKind::RParen)) {
            error(peek(), diag::syntaxError(),
                  "expected ')' after call arguments, found " +
                      tokenDescription(peek()));
        }
    } else {
        call->hasParenArgs = false;
    }
    if (check(TokenKind::LBrace)) {
        call->hasAttrBlock = true;
        parseAttributeBlock(call->attributes, "call");
    }
    call->span = callee ? callee->span : peek().span;
    if (!call->args.empty() || call->hasAttrBlock) {
        call->span = Span::merge(call->span, previous().span);
    }
    countNode(call->span);
    return call;
}

ExprPtr Parser::parsePostfix() {
    ExprPtr expr = parsePrimary();
    while (!isAtEnd()) {
        if (check(TokenKind::LParen)) {
            expr = parseCallOrAttrSuffix(expr);
            continue;
        }
        if (check(TokenKind::Dot)) {
            Token dot = advance();
            std::string member = expectIdentifierText("member name after '.'", true);
            auto mem = std::make_shared<Expr>();
            mem->kind = Expr::Kind::Member;
            mem->base = expr;
            mem->name = member;
            mem->text = member;
            mem->span = Span::merge(expr ? expr->span : dot.span, previous().span);
            countNode(mem->span);
            expr = mem;
            continue;
        }
        if (check(TokenKind::LBracket)) {
            Token lb = advance();
            ExprPtr index = parseExpression();
            expect(TokenKind::RBracket, "']' after index expression");
            auto idx = std::make_shared<Expr>();
            idx->kind = Expr::Kind::Index;
            idx->base = expr;
            idx->index = index;
            idx->span = Span::merge(expr ? expr->span : lb.span, previous().span);
            countNode(idx->span);
            expr = idx;
            continue;
        }
        break;
    }
    return expr;
}

ExprPtr Parser::parsePrimary() {
    const Token& tok = peek();
    if (tok.kind == TokenKind::Number) {
        Token t = advance();
        ExprPtr expr = t.isFloat
            ? makeFloatExpr(t.floatValue, t.text, t.span)
            : makeIntExpr(t.intValue, t.text, t.span);
        countNode(t.span);
        return expr;
    }
    if (tok.kind == TokenKind::String) {
        Token t = advance();
        ExprPtr expr = makeStringExpr(t.value, t.span);
        countNode(t.span);
        return expr;
    }
    if (tok.kind == TokenKind::KwTrue || tok.kind == TokenKind::KwFalse) {
        Token t = advance();
        ExprPtr expr = makeBoolExpr(t.kind == TokenKind::KwTrue, t.span);
        countNode(t.span);
        return expr;
    }
    if (tok.kind == TokenKind::KwNull) {
        Token t = advance();
        ExprPtr expr = makeNullExpr(t.span);
        countNode(t.span);
        return expr;
    }
    if (tok.kind == TokenKind::DType || tok.kind == TokenKind::Identifier) {
        Token t = advance();
        ExprPtr expr = makeIdentExpr(t.text, t.span);
        countNode(t.span);
        return expr;
    }
    if (tok.kind == TokenKind::LParen) {
        Token lp = advance();
        ExprPtr inner = parseExpression();
        if (!match(TokenKind::RParen)) {
            error(peek(), diag::syntaxError(),
                  "expected ')' to close parenthesized expression, found " +
                      tokenDescription(peek()));
        }
        if (inner && inner->kind != Expr::Kind::Error) {
            inner->span = Span::merge(lp.span, previous().span);
        }
        return inner;
    }
    if (tok.kind == TokenKind::LBracket) {
        Token lb = advance();
        auto list = std::make_shared<Expr>();
        list->kind = Expr::Kind::List;
        list->span = lb.span;
        parseInlineElements(list->elements);
        if (match(TokenKind::RBracket)) {
            list->span = Span::merge(lb.span, previous().span);
        } else {
            error(peek(), diag::syntaxError(),
                  "expected ']' to close list literal, found " +
                      tokenDescription(peek()));
        }
        countNode(list->span);
        return list;
    }
    if (tok.kind == TokenKind::Question) {
        Token q = advance();
        return makeWildcardExpr(q.span);
    }
    // Error recovery: do not consume closing delimiters.
    error(tok, diag::syntaxError(),
          "expected expression, found " + tokenDescription(tok));
    if (tok.kind != TokenKind::RParen && tok.kind != TokenKind::RBracket &&
        tok.kind != TokenKind::RBrace && tok.kind != TokenKind::Comma &&
        tok.kind != TokenKind::Semicolon && tok.kind != TokenKind::Colon &&
        tok.kind != TokenKind::Eof) {
        advance();
    }
    return makeErrorExpr(tok.span);
}

Program Parser::parse(std::vector<Token> tokens, std::string fileName,
                      DiagnosticBag& diagnostics, ParserOptions options) {
    Parser parser(std::move(tokens), std::move(fileName), diagnostics, options);
    return parser.parseProgram();
}

} // namespace qwan::compiler::frontend
