#include "parser.hpp"

#include <utility>

namespace qwan::compiler::frontend {

namespace {

bool isTypeNameToken(TokenKind kind) {
    switch (kind) {
        case TokenKind::Identifier:
        case TokenKind::KwInt:
        case TokenKind::KwFloat:
        case TokenKind::KwBool:
        case TokenKind::KwString:
        case TokenKind::KwTensor:
            return true;
        default:
            return false;
    }
}

bool isStatementStart(TokenKind kind) {
    switch (kind) {
        case TokenKind::KwLet:
        case TokenKind::KwConst:
        case TokenKind::KwIf:
        case TokenKind::KwFor:
        case TokenKind::KwWhile:
        case TokenKind::KwReturn:
        case TokenKind::LBrace:
            return true;
        default:
            return false;
    }
}

bool isExpressionDelimiter(TokenKind kind) {
    switch (kind) {
        case TokenKind::RBrace:
        case TokenKind::RParen:
        case TokenKind::RBracket:
        case TokenKind::Comma:
        case TokenKind::Semicolon:
        case TokenKind::Newline:
        case TokenKind::Eof:
            return true;
        default:
            return false;
    }
}

Token makeSyntheticErrorToken(const Span& span) {
    Token t;
    t.kind = TokenKind::Invalid;
    t.text = "<error>";
    t.span = span;
    return t;
}

} // namespace

Parser::Parser(std::vector<Token> tokens, std::string fileName,
               DiagnosticBag& diagnostics)
    : tokens_(std::move(tokens)), file_(std::move(fileName)),
      diagnostics_(diagnostics) {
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
    std::size_t idx = pos_;
    if (pos_ + 1 < tokens_.size()) ++pos_;
    return tokens_[idx];
}

bool Parser::check(TokenKind kind) const { return peek().kind == kind; }

bool Parser::match(TokenKind kind) {
    if (!check(kind)) return false;
    advance();
    return true;
}

bool Parser::expect(TokenKind kind, const std::string& what) {
    if (check(kind)) {
        advance();
        return true;
    }
    error(current(), "PARSE002",
          "expected " + what + ", found " + tokenKindName(current().kind));
    return false;
}

bool Parser::isAtEnd() const { return check(TokenKind::Eof); }

void Parser::error(const Token& tok, const std::string& code,
                   const std::string& message) {
    diagnostics_.error(code, message, tok.span, file_);
}

void Parser::errorAt(const Span& span, const std::string& code,
                     const std::string& message) {
    diagnostics_.error(code, message, span, file_);
}

void Parser::skipSeparators() {
    while (check(TokenKind::Newline) || check(TokenKind::Semicolon)) advance();
}

void Parser::skipNewlines() {
    while (check(TokenKind::Newline)) advance();
}

void Parser::consumeStatementEnd(const std::string& afterWhat) {
    if (match(TokenKind::Semicolon)) return;
    if (check(TokenKind::Newline)) {
        advance();
        return;
    }
    if (check(TokenKind::RBrace) || isAtEnd()) return;
    error(current(), "PARSE005",
          "expected ';' or newline after " + afterWhat);
    synchronizeStatement();
}

Token Parser::expectIdentifier(const std::string& what) {
    if (check(TokenKind::Identifier)) return advance();
    error(current(), "PARSE002",
          "expected identifier for " + what + ", found " +
              tokenKindName(current().kind));
    return makeSyntheticErrorToken(current().span);
}

std::string Parser::expectIdentifierText(const std::string& what) {
    Token t = expectIdentifier(what);
    return t.kind == TokenKind::Identifier ? t.text : std::string("<error>");
}

void Parser::synchronizeTopLevel() {
    if (!isAtEnd()) advance();
    while (!isAtEnd()) {
        if (check(TokenKind::Newline) || check(TokenKind::Semicolon)) {
            advance();
            return;
        }
        switch (current().kind) {
            case TokenKind::At:
            case TokenKind::KwVersion:
            case TokenKind::KwImport:
            case TokenKind::KwModel:
            case TokenKind::KwTensor:
            case TokenKind::KwOp:
            case TokenKind::KwGraph:
            case TokenKind::KwTrain:
                return;
            default:
                advance();
                break;
        }
    }
}

void Parser::synchronizeStatement() {
    while (!isAtEnd()) {
        if (check(TokenKind::Newline) || check(TokenKind::Semicolon)) {
            advance();
            return;
        }
        if (check(TokenKind::RBrace)) return;
        advance();
    }
}

void Parser::recoverToAttributeBoundary() {
    while (!isAtEnd()) {
        if (check(TokenKind::Newline) || check(TokenKind::Semicolon)) {
            advance();
            return;
        }
        if (check(TokenKind::RBrace)) return;
        advance();
    }
}

// ---- program / top level --------------------------------------------------

Program Parser::parseProgram() {
    Program program;
    Position startPos = current().span.begin;
    bool sawNonVersion = false;

    for (;;) {
        skipSeparators();
        if (isAtEnd()) break;
        std::size_t before = pos_;
        TokenKind kind = current().kind;

        if (kind == TokenKind::At || kind == TokenKind::KwVersion) {
            if (sawNonVersion) {
                errorAt(current().span, "PARSE007",
                        "version directive must appear before imports and declarations");
            }
            parseVersionDirective(program);
        } else if (kind == TokenKind::KwImport) {
            sawNonVersion = true;
            program.imports.push_back(parseImport());
        } else if (kind == TokenKind::KwModel) {
            sawNonVersion = true;
            if (program.hasModel) {
                errorAt(current().span, "PARSE009", "duplicate 'model' section");
            }
            ModelDecl model = parseModel();
            if (!program.hasModel) {
                program.hasModel = true;
                program.model = std::move(model);
            }
        } else if (kind == TokenKind::KwTensor) {
            sawNonVersion = true;
            program.tensors.push_back(parseTensor());
        } else if (kind == TokenKind::KwOp) {
            sawNonVersion = true;
            program.ops.push_back(parseOp());
        } else if (kind == TokenKind::KwGraph) {
            sawNonVersion = true;
            program.graphs.push_back(parseGraph());
        } else if (kind == TokenKind::KwTrain) {
            sawNonVersion = true;
            if (program.hasTrain) {
                errorAt(current().span, "PARSE009", "duplicate 'train' section");
            }
            TrainDecl train = parseTrain();
            if (!program.hasTrain) {
                program.hasTrain = true;
                program.train = std::move(train);
            }
        } else {
            error(current(), "PARSE001",
                  std::string("unexpected token ") +
                      tokenKindName(current().kind) + " at top level");
            synchronizeTopLevel();
        }

        if (pos_ == before && !isAtEnd()) advance();
    }

    if (!program.hasVersion) {
        errorAt(peek().span, "PARSE004", "missing version directive (expected 'version 1.0;')");
    }
    program.span = makeSpan(startPos, peek().span.end);
    return program;
}

void Parser::parseVersionDirective(Program& program) {
    Token startTok = current();
    if (match(TokenKind::At)) {
        if (!expect(TokenKind::KwVersion, "'version' after '@'")) {
            synchronizeTopLevel();
            return;
        }
    } else {
        advance(); // KwVersion
    }

    std::string version;
    Span endSpan = previous().span;
    while (!check(TokenKind::Semicolon) && !check(TokenKind::Newline) &&
           !isAtEnd()) {
        const Token& t = current();
        if (t.kind == TokenKind::String) {
            version += t.value;
            endSpan = t.span;
            advance();
        } else if (t.kind == TokenKind::Number) {
            version += t.text;
            endSpan = t.span;
            advance();
        } else if (t.kind == TokenKind::Dot) {
            version += ".";
            endSpan = t.span;
            advance();
        } else {
            error(t, "PARSE006",
                  "invalid token in version directive; expected a version number or string");
            endSpan = t.span;
            advance();
        }
    }
    Span directiveSpan = Span::merge(startTok.span, endSpan);
    if (version.empty()) {
        errorAt(directiveSpan, "PARSE006", "missing version value in version directive");
    }
    if (program.hasVersion) {
        errorAt(directiveSpan, "PARSE003", "duplicate version directive");
    } else {
        program.hasVersion = true;
        program.version = version;
        program.versionSpan = directiveSpan;
    }
    consumeStatementEnd("version directive");
}

ImportDecl Parser::parseImport() {
    ImportDecl imp;
    Token kw = advance(); // import
    Position start = kw.span.begin;
    if (check(TokenKind::String)) {
        Token pathTok = advance();
        imp.path = pathTok.value;
    } else {
        error(current(), "PARSE002", "expected string path after 'import'");
        if (!isExpressionDelimiter(current().kind)) advance();
    }
    if (match(TokenKind::KwAs)) {
        imp.alias = expectIdentifierText("import alias");
    }
    imp.span = makeSpan(start, previous().span.end);
    consumeStatementEnd("import declaration");
    return imp;
}

ModelDecl Parser::parseModel() {
    ModelDecl model;
    Token kw = advance(); // model
    Position start = kw.span.begin;
    model.name = expectIdentifierText("model name");
    parseBraceAttributes(model.attributes, "model");
    model.span = makeSpan(start, previous().span.end);
    return model;
}

void Parser::parseBraceAttributes(std::vector<Attribute>& out,
                                  const std::string& owner) {
    if (!expect(TokenKind::LBrace, "'{' to start " + owner + " body")) return;
    while (!check(TokenKind::RBrace) && !isAtEnd()) {
        skipSeparators();
        if (check(TokenKind::RBrace) || isAtEnd()) break;
        if (!check(TokenKind::Identifier)) {
            error(current(), "PARSE002",
                  "expected attribute name in " + owner + " body, found " +
                      tokenKindName(current().kind));
            recoverToAttributeBoundary();
            continue;
        }
        Attribute attr = parseOneAttribute(owner);
        out.push_back(std::move(attr));
        bool separated = false;
        if (check(TokenKind::Comma) || check(TokenKind::Semicolon) ||
            check(TokenKind::Newline)) {
            advance();
            separated = true;
        }
        if (!separated && !check(TokenKind::RBrace) && !isAtEnd()) {
            bool nextLooksLikeAttr =
                check(TokenKind::Identifier) &&
                (peek(1).kind == TokenKind::Assign ||
                 peek(1).kind == TokenKind::Colon);
            if (!nextLooksLikeAttr) {
                error(current(), "PARSE005",
                      "expected ',' or ';' between " + owner + " attributes");
                recoverToAttributeBoundary();
            }
        }
    }
    if (!expect(TokenKind::RBrace, "'}' to close " + owner + " body")) {
        // Ensure progress at top level; parser loop will recover.
    }
}

Attribute Parser::parseOneAttribute(const std::string& owner) {
    Attribute attr;
    Position start = current().span.begin;
    if (!check(TokenKind::Identifier)) {
        error(current(), "PARSE002",
              "expected attribute name in " + owner);
        attr.name = "<error>";
        attr.value = makeErrorExpr(current().span);
        attr.span = current().span;
        return attr;
    }
    Token nameTok = advance();
    attr.name = nameTok.text;
    if (!match(TokenKind::Assign) && !match(TokenKind::Colon)) {
        error(current(), "PARSE002",
              "expected '=' or ':' after attribute '" + attr.name + "'");
        if (!isExpressionDelimiter(current().kind) &&
            current().kind != TokenKind::RBrace) {
            // Keep whatever follows as the value if it can start an expression.
        }
    }
    skipNewlines();
    attr.value = parseExpression(0);
    attr.span = makeSpan(start, previous().span.end);
    return attr;
}

void Parser::parseInlineAttributes(std::vector<Attribute>& out) {
    while (check(TokenKind::Identifier) &&
           (peek(1).kind == TokenKind::Assign ||
            peek(1).kind == TokenKind::Colon)) {
        out.push_back(parseOneAttribute("declaration"));
        match(TokenKind::Comma);
    }
}

TypeExpr Parser::parseTypeExpr() {
    TypeExpr type;
    Position start = current().span.begin;
    if (check(TokenKind::LBracket)) {
        type.kind = TypeExpr::Kind::Shape;
        type.dims = parseShapeDims();
    } else if (check(TokenKind::Identifier) && current().text == "shape" &&
               peek(1).kind == TokenKind::LBracket) {
        advance();
        type.kind = TypeExpr::Kind::Shape;
        type.dims = parseShapeDims();
    } else if (isTypeNameToken(current().kind)) {
        Token nameTok = advance();
        type.kind = TypeExpr::Kind::Named;
        type.name = nameTok.text;
        if (check(TokenKind::LBracket)) {
            type.kind = TypeExpr::Kind::Shape;
            type.dims = parseShapeDims();
        }
    } else {
        error(current(), "PARSE002",
              "expected type or shape, found " +
                  std::string(tokenKindName(current().kind)));
        type.kind = TypeExpr::Kind::Named;
        type.name = "<error>";
        if (!isExpressionDelimiter(current().kind)) advance();
    }
    type.span = makeSpan(start, previous().span.end);
    return type;
}

std::vector<ExprPtr> Parser::parseShapeDims() {
    std::vector<ExprPtr> dims;
    if (!expect(TokenKind::LBracket, "'[' to start shape")) return dims;
    while (!check(TokenKind::RBracket) && !isAtEnd()) {
        if (match(TokenKind::Comma)) continue;
        ExprPtr dim = parseExpression(0);
        dims.push_back(dim);
        if (match(TokenKind::Comma)) continue;
        if (check(TokenKind::RBracket)) break;
        error(current(), "PARSE008",
              "expected ',' or ']' in shape, found " +
                  std::string(tokenKindName(current().kind)));
        while (!check(TokenKind::Comma) && !check(TokenKind::RBracket) &&
               !isAtEnd() && !check(TokenKind::Newline)) {
            advance();
        }
        if (match(TokenKind::Comma)) continue;
        break;
    }
    expect(TokenKind::RBracket, "']' to close shape");
    return dims;
}

TensorDecl Parser::parseTensor() {
    TensorDecl tensor;
    Token kw = advance(); // tensor
    Position start = kw.span.begin;
    tensor.name = expectIdentifierText("tensor name");
    bool braceBody = false;
    if (match(TokenKind::Colon)) {
        tensor.hasType = true;
        tensor.type = parseTypeExpr();
    }
    if (check(TokenKind::LBrace)) {
        braceBody = true;
        parseBraceAttributes(tensor.attributes, "tensor");
    } else if (tensor.hasType) {
        parseInlineAttributes(tensor.attributes);
    } else {
        error(current(), "PARSE002",
              "expected ':' type, shape, or '{' after tensor name");
    }
    tensor.span = makeSpan(start, previous().span.end);
    if (!braceBody) {
        consumeStatementEnd("tensor declaration");
    }
    return tensor;
}

OpParam Parser::parseOpParam() {
    OpParam param;
    Position start = current().span.begin;
    param.name = expectIdentifierText("op parameter");
    if (match(TokenKind::Question)) param.optional = true;
    if (match(TokenKind::Colon)) {
        param.hasType = true;
        param.type = parseTypeExpr();
    }
    if (match(TokenKind::Assign)) {
        skipNewlines();
        param.defaultValue = parseExpression(0);
        param.optional = true;
    }
    param.span = makeSpan(start, previous().span.end);
    return param;
}

void Parser::parseOpBody(OpDecl& op) {
    expect(TokenKind::LBrace, "'{' to start op body");
    while (!check(TokenKind::RBrace) && !isAtEnd()) {
        skipSeparators();
        if (check(TokenKind::RBrace) || isAtEnd()) break;
        if (match(TokenKind::KwAttr)) {
            OpAttributeDecl attr;
            Position start = previous().span.begin;
            attr.name = expectIdentifierText("op attribute name");
            if (match(TokenKind::Colon)) {
                attr.hasType = true;
                attr.type = parseTypeExpr();
            }
            if (match(TokenKind::Assign)) {
                skipNewlines();
                attr.defaultValue = parseExpression(0);
            }
            attr.span = makeSpan(start, previous().span.end);
            op.attributes.push_back(std::move(attr));
            consumeStatementEnd("op attribute declaration");
        } else if (check(TokenKind::Identifier) &&
                   peek(1).kind == TokenKind::Assign) {
            OpAttributeDecl attr;
            Position start = current().span.begin;
            attr.name = advance().text;
            advance(); // '='
            skipNewlines();
            attr.defaultValue = parseExpression(0);
            attr.span = makeSpan(start, previous().span.end);
            op.attributes.push_back(std::move(attr));
            consumeStatementEnd("op attribute declaration");
        } else {
            error(current(), "PARSE010",
                  "expected 'attr' declaration in op body, found " +
                      std::string(tokenKindName(current().kind)));
            recoverToAttributeBoundary();
        }
    }
    expect(TokenKind::RBrace, "'}' to close op body");
}

OpDecl Parser::parseOp() {
    OpDecl op;
    Token kw = advance(); // op
    Position start = kw.span.begin;
    op.name = expectIdentifierText("op name");
    if (!expect(TokenKind::LParen, "'(' after op name")) {
        // Attempt to synchronize to end of declaration.
        op.span = makeSpan(start, previous().span.end);
        synchronizeStatement();
        return op;
    }
    while (!check(TokenKind::RParen) && !isAtEnd()) {
        if (match(TokenKind::Comma)) continue;
        op.params.push_back(parseOpParam());
        if (match(TokenKind::Comma)) continue;
        if (check(TokenKind::RParen)) break;
        error(current(), "PARSE008",
              "expected ',' or ')' in op parameter list, found " +
                  std::string(tokenKindName(current().kind)));
        while (!check(TokenKind::Comma) && !check(TokenKind::RParen) &&
               !isAtEnd() && !check(TokenKind::Newline)) {
            advance();
        }
        match(TokenKind::Comma);
    }
    expect(TokenKind::RParen, "')' after op parameters");
    if (match(TokenKind::Arrow)) {
        op.hasReturnType = true;
        op.returnType = parseTypeExpr();
    }
    bool hadBody = false;
    if (check(TokenKind::LBrace)) {
        hadBody = true;
        parseOpBody(op);
    }
    op.span = makeSpan(start, previous().span.end);
    if (!hadBody) consumeStatementEnd("op declaration");
    return op;
}

GraphIO Parser::parseGraphIO(GraphIO::Direction dir) {
    GraphIO io;
    io.direction = dir;
    Position start = previous().span.begin; // input/output keyword
    io.name = expectIdentifierText("graph input/output name");
    if (match(TokenKind::Colon)) {
        io.hasType = true;
        io.type = parseTypeExpr();
    }
    if (dir == GraphIO::Direction::Output && match(TokenKind::Assign)) {
        skipNewlines();
        io.source = parseExpression(0);
    }
    parseInlineAttributes(io.attributes);
    io.span = makeSpan(start, previous().span.end);
    consumeStatementEnd("graph input/output declaration");
    return io;
}

GraphDecl Parser::parseGraph() {
    GraphDecl graph;
    Token kw = advance(); // graph
    Position start = kw.span.begin;
    graph.name = expectIdentifierText("graph name");
    if (!expect(TokenKind::LBrace, "'{' to start graph body")) {
        graph.span = makeSpan(start, previous().span.end);
        synchronizeStatement();
        return graph;
    }
    while (!check(TokenKind::RBrace) && !isAtEnd()) {
        skipSeparators();
        if (check(TokenKind::RBrace) || isAtEnd()) break;
        if (match(TokenKind::KwInput)) {
            graph.ios.push_back(parseGraphIO(GraphIO::Direction::Input));
        } else if (match(TokenKind::KwOutput)) {
            graph.ios.push_back(parseGraphIO(GraphIO::Direction::Output));
        } else if (match(TokenKind::KwLet)) {
            GraphNode node;
            Position nstart = previous().span.begin;
            node.name = expectIdentifierText("graph node name");
            if (!match(TokenKind::Assign)) {
                error(current(), "PARSE002",
                      "expected '=' after graph node name '" + node.name + "'");
                synchronizeStatement();
                continue;
            }
            skipNewlines();
            node.value = parseExpression(0);
            node.span = makeSpan(nstart, previous().span.end);
            graph.nodes.push_back(std::move(node));
            consumeStatementEnd("graph node");
        } else if (check(TokenKind::Identifier) &&
                   peek(1).kind == TokenKind::Assign) {
            GraphNode node;
            Token nameTok = advance();
            advance(); // '='
            node.name = nameTok.text;
            skipNewlines();
            node.value = parseExpression(0);
            node.span = makeSpan(nameTok.span.begin, previous().span.end);
            graph.nodes.push_back(std::move(node));
            consumeStatementEnd("graph node");
        } else {
            error(current(), "PARSE010",
                  "unexpected token " +
                      std::string(tokenKindName(current().kind)) +
                      " in graph body");
            synchronizeStatement();
        }
    }
    expect(TokenKind::RBrace, "'}' to close graph body");
    graph.span = makeSpan(start, previous().span.end);
    return graph;
}

TrainDecl Parser::parseTrain() {
    TrainDecl train;
    Token kw = advance(); // train
    Position start = kw.span.begin;
    if (check(TokenKind::Identifier)) {
        train.name = advance().text;
    }
    if (!expect(TokenKind::LBrace, "'{' to start train body")) {
        train.span = makeSpan(start, previous().span.end);
        synchronizeStatement();
        return train;
    }
    while (!check(TokenKind::RBrace) && !isAtEnd()) {
        skipSeparators();
        if (check(TokenKind::RBrace) || isAtEnd()) break;
        if (isStatementStart(current().kind)) {
            StmtPtr stmt = parseStatement();
            if (stmt) train.statements.push_back(std::move(stmt));
        } else if (check(TokenKind::Identifier) &&
                   (peek(1).kind == TokenKind::Assign ||
                    peek(1).kind == TokenKind::Colon)) {
            train.attributes.push_back(parseOneAttribute("train"));
            consumeStatementEnd("training configuration entry");
        } else {
            error(current(), "PARSE010",
                  "unexpected token " +
                      std::string(tokenKindName(current().kind)) +
                      " in train body");
            synchronizeStatement();
        }
    }
    expect(TokenKind::RBrace, "'}' to close train body");
    train.span = makeSpan(start, previous().span.end);
    return train;
}

// ---- expressions ----------------------------------------------------------

bool Parser::binaryOpFor(TokenKind kind, BinaryOp& op, int& precedence) const {
    switch (kind) {
        case TokenKind::Star: op = BinaryOp::Mul; precedence = 70; return true;
        case TokenKind::Slash: op = BinaryOp::Div; precedence = 70; return true;
        case TokenKind::Percent: op = BinaryOp::Mod; precedence = 70; return true;
        case TokenKind::Plus: op = BinaryOp::Add; precedence = 60; return true;
        case TokenKind::Minus: op = BinaryOp::Sub; precedence = 60; return true;
        case TokenKind::Less: op = BinaryOp::Less; precedence = 50; return true;
        case TokenKind::LessEq: op = BinaryOp::LessEq; precedence = 50; return true;
        case TokenKind::Greater: op = BinaryOp::Greater; precedence = 50; return true;
        case TokenKind::GreaterEq: op = BinaryOp::GreaterEq; precedence = 50; return true;
        case TokenKind::EqEq: op = BinaryOp::Eq; precedence = 45; return true;
        case TokenKind::NotEq: op = BinaryOp::NotEq; precedence = 45; return true;
        case TokenKind::AndAnd: op = BinaryOp::And; precedence = 40; return true;
        case TokenKind::OrOr: op = BinaryOp::Or; precedence = 35; return true;
        default:
            precedence = 0;
            return false;
    }
}

ExprPtr Parser::parseExpression(int minPrecedence) {
    ExprPtr left = parsePrefix();
    for (;;) {
        if (check(TokenKind::LParen)) {
            Span startSpan = Span::merge(left->span, current().span);
            left = parseCall(left, startSpan);
            continue;
        }
        if (check(TokenKind::Dot)) {
            advance(); // '.'
            if (!check(TokenKind::Identifier) &&
                !isTypeNameToken(current().kind)) {
                error(current(), "PARSE002",
                      "expected member name after '.'");
                auto err = makeErrorExpr(
                    makeSpan(left->span.begin, previous().span.end));
                left = err;
                continue;
            }
            Token member = advance();
            auto node = std::make_shared<Expr>();
            node->kind = Expr::Kind::Member;
            node->base = left;
            node->name = member.text;
            node->text = member.text;
            node->span = makeSpan(left->span.begin, member.span.end);
            left = node;
            continue;
        }
        if (check(TokenKind::LBracket)) {
            advance(); // '['
            skipNewlines();
            ExprPtr idx = parseExpression(0);
            if (!expect(TokenKind::RBracket, "']' after index expression")) {
                if (!isExpressionDelimiter(current().kind)) advance();
            }
            auto node = std::make_shared<Expr>();
            node->kind = Expr::Kind::Index;
            node->base = left;
            node->index = idx;
            node->span = makeSpan(left->span.begin, previous().span.end);
            left = node;
            continue;
        }
        if (check(TokenKind::Question) && minPrecedence <= 20) {
            advance(); // '?'
            skipNewlines();
            ExprPtr thenExpr = parseExpression(0);
            if (!expect(TokenKind::Colon, "':' in conditional expression")) {
                // Continue with an error branch.
            }
            skipNewlines();
            ExprPtr elseExpr = parseExpression(20);
            auto node = std::make_shared<Expr>();
            node->kind = Expr::Kind::Conditional;
            node->lhs = left;
            node->rhs = thenExpr;
            node->third = elseExpr;
            node->span = makeSpan(left->span.begin, elseExpr->span.end);
            left = node;
            continue;
        }

        BinaryOp op = BinaryOp::Add;
        int precedence = 0;
        if (!binaryOpFor(current().kind, op, precedence)) break;
        if (precedence < minPrecedence) break;
        advance(); // operator
        skipNewlines();
        ExprPtr right = parseExpression(precedence + 1);
        auto node = std::make_shared<Expr>();
        node->kind = Expr::Kind::Binary;
        node->binaryOp = op;
        node->lhs = left;
        node->rhs = right;
        node->span = makeSpan(left->span.begin, right->span.end);
        left = node;
    }
    return left;
}

ExprPtr Parser::parsePrefix() {
    if (isAtEnd()) {
        error(current(), "PARSE001", "unexpected end of file in expression");
        return makeErrorExpr(current().span);
    }
    const Token tok = current();
    switch (tok.kind) {
        case TokenKind::Number: {
            advance();
            if (tok.isFloat) {
                return makeFloatExpr(tok.floatValue, tok.text, tok.suffix,
                                     tok.span);
            }
            return makeIntExpr(tok.intValue, tok.text, tok.suffix, tok.span);
        }
        case TokenKind::String:
            advance();
            return makeStringExpr(tok.value, tok.span);
        case TokenKind::KwTrue:
            advance();
            return makeBoolExpr(true, tok.span);
        case TokenKind::KwFalse:
            advance();
            return makeBoolExpr(false, tok.span);
        case TokenKind::KwNull:
            advance();
            return makeNullExpr(tok.span);
        case TokenKind::Identifier: {
            if (tok.text == "shape" &&
                peek(1).kind == TokenKind::LBracket) {
                advance(); // 'shape'
                return parseShapeLiteral(tok.span);
            }
            advance();
            return makeIdentExpr(tok.text, tok.span);
        }
        case TokenKind::KwInt:
        case TokenKind::KwFloat:
        case TokenKind::KwBool:
        case TokenKind::KwString:
        case TokenKind::KwTensor: {
            advance();
            return makeIdentExpr(tok.text, tok.span);
        }
        case TokenKind::Minus:
        case TokenKind::Plus:
        case TokenKind::Bang: {
            advance();
            skipNewlines();
            UnaryOp op = UnaryOp::Neg;
            if (tok.kind == TokenKind::Plus) op = UnaryOp::Pos;
            if (tok.kind == TokenKind::Bang) op = UnaryOp::Not;
            ExprPtr operand = parseExpression(80);
            auto node = std::make_shared<Expr>();
            node->kind = Expr::Kind::Unary;
            node->unaryOp = op;
            node->lhs = operand;
            node->span = makeSpan(tok.span.begin, operand->span.end);
            return node;
        }
        case TokenKind::LParen:
            return parseTupleOrGroup();
        case TokenKind::LBracket:
            return parseListLiteral();
        default: {
            error(current(), "PARSE001",
                  std::string("unexpected token ") +
                      tokenKindName(current().kind) + " in expression");
            if (!isExpressionDelimiter(current().kind)) {
                Token bad = advance();
                return makeErrorExpr(bad.span);
            }
            return makeErrorExpr(current().span);
        }
    }
}

ExprPtr Parser::parseCall(ExprPtr callee, const Span& startSpan) {
    auto node = std::make_shared<Expr>();
    node->kind = Expr::Kind::Call;
    node->base = callee;
    advance(); // '('
    while (!check(TokenKind::RParen) && !isAtEnd()) {
        skipNewlines();
        if (check(TokenKind::RParen)) break;
        if (match(TokenKind::Comma)) continue;
        CallArg arg;
        Position argStart = current().span.begin;
        bool named = false;
        if ((check(TokenKind::Identifier) || isTypeNameToken(current().kind)) &&
            (peek(1).kind == TokenKind::Assign ||
             peek(1).kind == TokenKind::Colon)) {
            Token nameTok = advance();
            advance(); // '=' or ':'
            skipNewlines();
            arg.name = nameTok.text;
            named = true;
        }
        arg.value = parseExpression(0);
        arg.span = makeSpan(argStart, arg.value ? arg.value->span.end
                                                : previous().span.end);
        node->args.push_back(std::move(arg));
        (void)named;
        if (match(TokenKind::Comma)) continue;
        if (check(TokenKind::RParen)) break;
        error(current(), "PARSE008",
              "expected ',' or ')' in argument list, found " +
                  std::string(tokenKindName(current().kind)));
        while (!check(TokenKind::Comma) && !check(TokenKind::RParen) &&
               !isAtEnd() && !check(TokenKind::Newline)) {
            advance();
        }
        if (match(TokenKind::Comma)) continue;
        break;
    }
    expect(TokenKind::RParen, "')' to close argument list");
    node->span = makeSpan(startSpan.begin, previous().span.end);
    return node;
}

ExprPtr Parser::parseTupleOrGroup() {
    Span startSpan = current().span;
    advance(); // '('
    if (match(TokenKind::RParen)) {
        auto node = std::make_shared<Expr>();
        node->kind = Expr::Kind::Tuple;
        node->span = makeSpan(startSpan.begin, previous().span.end);
        return node;
    }
    ExprPtr first = parseExpression(0);
    if (!check(TokenKind::Comma)) {
        if (!expect(TokenKind::RParen, "')' to close grouped expression")) {
            // best-effort: keep grouped value
        }
        return first;
    }
    auto node = std::make_shared<Expr>();
    node->kind = Expr::Kind::Tuple;
    node->elements.push_back(first);
    while (match(TokenKind::Comma)) {
        if (check(TokenKind::RParen)) break;
        node->elements.push_back(parseExpression(0));
    }
    expect(TokenKind::RParen, "')' to close tuple");
    node->span = makeSpan(startSpan.begin, previous().span.end);
    return node;
}

ExprPtr Parser::parseListLiteral() {
    Span startSpan = current().span;
    advance(); // '['
    auto node = std::make_shared<Expr>();
    node->kind = Expr::Kind::List;
    while (!check(TokenKind::RBracket) && !isAtEnd()) {
        if (match(TokenKind::Comma)) continue;
        ExprPtr elem = parseExpression(0);
        node->elements.push_back(elem);
        if (match(TokenKind::Comma)) continue;
        if (check(TokenKind::RBracket)) break;
        error(current(), "PARSE008",
              "expected ',' or ']' in list literal, found " +
                  std::string(tokenKindName(current().kind)));
        while (!check(TokenKind::Comma) && !check(TokenKind::RBracket) &&
               !isAtEnd() && !check(TokenKind::Newline)) {
            advance();
        }
        if (match(TokenKind::Comma)) continue;
        break;
    }
    expect(TokenKind::RBracket, "']' to close list literal");
    node->span = makeSpan(startSpan.begin, previous().span.end);
    return node;
}

ExprPtr Parser::parseShapeLiteral(const Span& startSpan) {
    auto node = std::make_shared<Expr>();
    node->kind = Expr::Kind::Shape;
    if (!expect(TokenKind::LBracket, "'[' after 'shape'")) {
        node->span = makeSpan(startSpan.begin, previous().span.end);
        return node;
    }
    while (!check(TokenKind::RBracket) && !isAtEnd()) {
        if (match(TokenKind::Comma)) continue;
        node->elements.push_back(parseExpression(0));
        if (match(TokenKind::Comma)) continue;
        if (check(TokenKind::RBracket)) break;
        error(current(), "PARSE008",
              "expected ',' or ']' in shape expression, found " +
                  std::string(tokenKindName(current().kind)));
        while (!check(TokenKind::Comma) && !check(TokenKind::RBracket) &&
               !isAtEnd() && !check(TokenKind::Newline)) {
            advance();
        }
        if (match(TokenKind::Comma)) continue;
        break;
    }
    expect(TokenKind::RBracket, "']' to close shape expression");
    node->span = makeSpan(startSpan.begin, previous().span.end);
    return node;
}

// ---- statements -----------------------------------------------------------

StmtPtr Parser::parseStatement() {
    StmtPtr stmt = std::make_shared<Stmt>();
    Position start = current().span.begin;

    if (match(TokenKind::KwLet) || match(TokenKind::KwConst)) {
        Token kw = previous();
        stmt->kind = Stmt::Kind::Let;
        stmt->isConst = kw.kind == TokenKind::KwConst;
        stmt->name = expectIdentifierText("variable name");
        if (!match(TokenKind::Assign)) {
            error(current(), "PARSE002",
                  "expected '=' after variable name '" + stmt->name + "'");
            synchronizeStatement();
        } else {
            skipNewlines();
            stmt->value = parseExpression(0);
        }
        stmt->span = makeSpan(start, previous().span.end);
        consumeStatementEnd("variable declaration");
        return stmt;
    }
    if (match(TokenKind::KwIf)) {
        stmt->kind = Stmt::Kind::If;
        stmt->condition = parseExpression(0);
        stmt->thenStmt = parseStatementOrBlock();
        if (match(TokenKind::KwElse)) {
            stmt->elseStmt = parseStatementOrBlock();
        }
        stmt->span = makeSpan(start, previous().span.end);
        return stmt;
    }
    if (match(TokenKind::KwWhile)) {
        stmt->kind = Stmt::Kind::While;
        stmt->condition = parseExpression(0);
        stmt->body = parseStatementOrBlock();
        stmt->span = makeSpan(start, previous().span.end);
        return stmt;
    }
    if (match(TokenKind::KwFor)) {
        stmt->kind = Stmt::Kind::For;
        stmt->loopVar = expectIdentifierText("loop variable");
        if (!expect(TokenKind::KwIn, "'in' in for loop")) {
            synchronizeStatement();
        }
        stmt->iterable = parseExpression(0);
        stmt->body = parseStatementOrBlock();
        stmt->span = makeSpan(start, previous().span.end);
        return stmt;
    }
    if (match(TokenKind::KwReturn)) {
        stmt->kind = Stmt::Kind::Return;
        if (!check(TokenKind::Semicolon) && !check(TokenKind::Newline) &&
            !check(TokenKind::RBrace) && !isAtEnd()) {
            stmt->expr = parseExpression(0);
        }
        stmt->span = makeSpan(start, previous().span.end);
        consumeStatementEnd("return statement");
        return stmt;
    }
    if (check(TokenKind::LBrace)) {
        return parseBlockStatement();
    }

    ExprPtr lhs = parseExpression(0);
    if (match(TokenKind::Assign)) {
        skipNewlines();
        stmt->kind = Stmt::Kind::Assign;
        stmt->target = lhs;
        stmt->value = parseExpression(0);
    } else {
        stmt->kind = Stmt::Kind::Expr;
        stmt->expr = lhs;
    }
    stmt->span = makeSpan(start, previous().span.end);
    consumeStatementEnd("statement");
    return stmt;
}

StmtPtr Parser::parseBlockStatement() {
    auto block = std::make_shared<Stmt>();
    block->kind = Stmt::Kind::Block;
    Position start = current().span.begin;
    if (!expect(TokenKind::LBrace, "'{' to start block")) {
        block->span = makeSpan(start, previous().span.end);
        return block;
    }
    for (;;) {
        skipSeparators();
        if (check(TokenKind::RBrace) || isAtEnd()) break;
        std::size_t before = pos_;
        StmtPtr stmt = parseStatement();
        if (stmt) block->statements.push_back(std::move(stmt));
        if (pos_ == before && !isAtEnd() && !check(TokenKind::RBrace)) {
            advance();
        }
    }
    expect(TokenKind::RBrace, "'}' to close block");
    block->span = makeSpan(start, previous().span.end);
    return block;
}

StmtPtr Parser::parseStatementOrBlock() {
    if (check(TokenKind::LBrace)) return parseBlockStatement();
    if (isAtEnd()) {
        error(current(), "PARSE002", "expected statement or block");
        auto s = std::make_shared<Stmt>();
        s->kind = Stmt::Kind::Expr;
        s->expr = makeErrorExpr(current().span);
        s->span = current().span;
        return s;
    }
    return parseStatement();
}

Program Parser::parse(std::vector<Token> tokens, std::string fileName,
                      DiagnosticBag& diagnostics) {
    Parser parser(std::move(tokens), std::move(fileName), diagnostics);
    return parser.parseProgram();
}

} // namespace qwan::compiler::frontend
