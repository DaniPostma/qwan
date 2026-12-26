// QWAN compiler frontend — deterministic AST dump / serialization helpers.
#include "ast_dump.hpp"
#include "settings.hpp"

#include <sstream>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

namespace {

std::string spanLoc(const Span& s) {
    std::ostringstream os;
    os << s.begin.line << ':' << s.begin.column << '-' << s.end.line << ':'
       << s.end.column;
    return os.str();
}

std::string typeExprText(const TypeExpr& t) {
    std::ostringstream os;
    os << t.dtype << '[';
    for (std::size_t i = 0; i < t.dims.size(); ++i) {
        if (i) os << ", ";
        if (t.dims[i]) os << dumpExpr(t.dims[i]);
        else os << "<null>";
    }
    os << ']';
    return os.str();
}

std::string exprText(const ExprPtr& e) {
    if (!e) return "<null>";
    const Expr& x = *e;
    std::ostringstream os;
    switch (x.kind) {
        case Expr::Kind::Error: return "<error>";
        case Expr::Kind::IntLit: return x.text.empty() ? std::to_string(x.intValue) : x.text;
        case Expr::Kind::FloatLit: return x.text.empty() ? std::to_string(x.floatValue) : x.text;
        case Expr::Kind::BoolLit: return x.boolValue ? "true" : "false";
        case Expr::Kind::StringLit: return "\"" + jsonEscapeString(x.stringValue) + "\"";
        case Expr::Kind::NullLit: return "null";
        case Expr::Kind::Ident: return x.name;
        case Expr::Kind::Wildcard: return "?";
        case Expr::Kind::Member:
            return exprText(x.base) + "." + x.name;
        case Expr::Kind::Unary:
            return std::string(unaryOpName(x.unaryOp)) + exprText(x.lhs);
        case Expr::Kind::Binary:
            return "(" + exprText(x.lhs) + " " + binaryOpName(x.binaryOp) + " " +
                   exprText(x.rhs) + ")";
        case Expr::Kind::Conditional:
            return "(" + exprText(x.lhs) + " ? " + exprText(x.rhs) + " : " +
                   exprText(x.third) + ")";
        case Expr::Kind::Call: {
            os << exprText(x.base) << '(';
            for (std::size_t i = 0; i < x.args.size(); ++i) {
                if (i) os << ", ";
                if (!x.args[i].name.empty()) os << x.args[i].name << " = ";
                os << exprText(x.args[i].value);
            }
            os << ')';
            if (!x.attributes.empty()) {
                os << " { ";
                for (const Attribute& a : x.attributes) {
                    os << a.name << " = " << exprText(a.value) << "; ";
                }
                os << '}';
            }
            return os.str();
        }
        case Expr::Kind::Index:
            return exprText(x.base) + "[" + exprText(x.index) + "]";
        case Expr::Kind::Tuple:
        case Expr::Kind::List:
        case Expr::Kind::Shape: {
            const char* open = x.kind == Expr::Kind::Tuple ? "(" : "[";
            const char* close = x.kind == Expr::Kind::Tuple ? ")" : "]";
            os << open;
            for (std::size_t i = 0; i < x.elements.size(); ++i) {
                if (i) os << ", ";
                os << exprText(x.elements[i]);
            }
            os << close;
            return os.str();
        }
    }
    return "<expr>";
}

std::string jsonStr(const std::string& s) {
    return "\"" + jsonEscapeString(s) + "\"";
}

std::string jSpan(const Span& s) {
    std::ostringstream os;
    os << "{\"line\":" << s.begin.line << ",\"column\":" << s.begin.column
       << ",\"end_line\":" << s.end.line << ",\"end_column\":" << s.end.column
       << ",\"offset\":" << s.begin.offset << ",\"end_offset\":" << s.end.offset
       << '}';
    return os.str();
}

std::string jExpr(const ExprPtr& e) {
    if (!e) return "null";
    const Expr& x = *e;
    std::ostringstream os;
    os << '{';
    const char* kind = "Error";
    switch (x.kind) {
        case Expr::Kind::Error: kind = "Error"; break;
        case Expr::Kind::IntLit: kind = "IntLit"; break;
        case Expr::Kind::FloatLit: kind = "FloatLit"; break;
        case Expr::Kind::BoolLit: kind = "BoolLit"; break;
        case Expr::Kind::StringLit: kind = "StringLit"; break;
        case Expr::Kind::NullLit: kind = "NullLit"; break;
        case Expr::Kind::Ident: kind = "Ident"; break;
        case Expr::Kind::Member: kind = "Member"; break;
        case Expr::Kind::Unary: kind = "Unary"; break;
        case Expr::Kind::Binary: kind = "Binary"; break;
        case Expr::Kind::Conditional: kind = "Conditional"; break;
        case Expr::Kind::Call: kind = "Call"; break;
        case Expr::Kind::Index: kind = "Index"; break;
        case Expr::Kind::Tuple: kind = "Tuple"; break;
        case Expr::Kind::List: kind = "List"; break;
        case Expr::Kind::Shape: kind = "Shape"; break;
        case Expr::Kind::Wildcard: kind = "Wildcard"; break;
    }
    os << "\"kind\":" << jsonStr(kind) << ",\"text\":" << jsonStr(x.text)
       << ",\"name\":" << jsonStr(x.name);
    if (x.kind == Expr::Kind::IntLit) {
        os << ",\"value\":" << x.intValue;
    } else if (x.kind == Expr::Kind::FloatLit) {
        os << ",\"value\":" << x.floatValue;
    } else if (x.kind == Expr::Kind::BoolLit) {
        os << ",\"value\":" << (x.boolValue ? "true" : "false");
    } else if (x.kind == Expr::Kind::StringLit) {
        os << ",\"value\":" << jsonStr(x.stringValue);
    }
    if (x.base) os << ",\"base\":" << jExpr(x.base);
    if (x.index) os << ",\"index\":" << jExpr(x.index);
    if (x.lhs) os << ",\"lhs\":" << jExpr(x.lhs);
    if (x.rhs) os << ",\"rhs\":" << jExpr(x.rhs);
    if (x.third) os << ",\"third\":" << jExpr(x.third);
    if (!x.elements.empty()) {
        os << ",\"elements\":[";
        for (std::size_t i = 0; i < x.elements.size(); ++i) {
            if (i) os << ',';
            os << jExpr(x.elements[i]);
        }
        os << ']';
    }
    if (!x.args.empty()) {
        os << ",\"args\":[";
        for (std::size_t i = 0; i < x.args.size(); ++i) {
            if (i) os << ',';
            os << "{\"name\":" << jsonStr(x.args[i].name)
               << ",\"value\":" << jExpr(x.args[i].value) << '}';
        }
        os << ']';
    }
    if (!x.attributes.empty()) {
        os << ",\"attributes\":[";
        for (std::size_t i = 0; i < x.attributes.size(); ++i) {
            if (i) os << ',';
            os << "{\"name\":" << jsonStr(x.attributes[i].name)
               << ",\"value\":" << jExpr(x.attributes[i].value) << '}';
        }
        os << ']';
    }
    os << ",\"span\":" << jSpan(x.span) << '}';
    return os.str();
}

std::string jTypeExpr(const TypeExpr& t) {
    std::ostringstream os;
    os << "{\"dtype\":" << jsonStr(t.dtype) << ",\"dims\":[";
    for (std::size_t i = 0; i < t.dims.size(); ++i) {
        if (i) os << ',';
        os << jExpr(t.dims[i]);
    }
    os << "]}";
    return os.str();
}

std::string jEntries(const std::vector<MetaEntry>& entries) {
    std::ostringstream os;
    os << '{';
    for (std::size_t i = 0; i < entries.size(); ++i) {
        if (i) os << ',';
        os << jsonStr(entries[i].key) << ':' << jExpr(entries[i].value);
    }
    os << '}';
    return os.str();
}

void textEntries(const std::vector<MetaEntry>& entries, std::ostringstream& os,
                 const std::string& pad) {
    for (const MetaEntry& e : entries) {
        os << pad << e.key << " = " << exprText(e.value) << ";\n";
    }
}

void textConfig(const ConfigBlock& b, std::ostringstream& os,
                const std::string& pad) {
    os << pad << configBlockKindName(b.kind) << " " << b.keyword;
    if (!b.name.empty()) os << " " << b.name;
    os << " {\n";
    for (const ConfigEntry& e : b.entries) {
        os << pad << "  " << e.key << " = " << exprText(e.value) << ";\n";
    }
    for (const ConfigBlock& c : b.blocks) textConfig(c, os, pad + "  ");
    os << pad << "}\n";
}

std::string jConfig(const ConfigBlock& b) {
    std::ostringstream os;
    os << "{\"kind\":" << jsonStr(configBlockKindName(b.kind))
       << ",\"keyword\":" << jsonStr(b.keyword)
       << ",\"name\":" << jsonStr(b.name) << ",\"entries\":{";
    for (std::size_t i = 0; i < b.entries.size(); ++i) {
        if (i) os << ',';
        os << jsonStr(b.entries[i].key) << ':' << jExpr(b.entries[i].value);
    }
    os << "},\"blocks\":[";
    for (std::size_t i = 0; i < b.blocks.size(); ++i) {
        if (i) os << ',';
        os << jConfig(b.blocks[i]);
    }
    os << "]}";
    return os.str();
}

std::string jTensor(const TensorDecl& t) {
    std::ostringstream os;
    os << "{\"name\":" << jsonStr(t.name) << ",\"type\":"
       << jTypeExpr(t.type) << ",\"span\":" << jSpan(t.span) << ",\"has_quant\":"
       << (t.hasQuant ? "true" : "false") << ",\"attributes\":[";
    for (std::size_t i = 0; i < t.attributes.size(); ++i) {
        if (i) os << ',';
        os << "{\"name\":" << jsonStr(t.attributes[i].name)
           << ",\"value\":" << jExpr(t.attributes[i].value) << '}';
    }
    os << "]}";
    return os.str();
}

std::string jStmt(const StmtPtr& st) {
    if (!st) return "null";
    std::ostringstream os;
    const char* kind = st->kind == Stmt::Kind::Let
                           ? "Let"
                           : st->kind == Stmt::Kind::Return
                                 ? "Return"
                                 : st->kind == Stmt::Kind::ExprStmt ? "ExprStmt"
                                                                    : "Error";
    os << "{\"kind\":" << jsonStr(kind) << ",\"name\":" << jsonStr(st->name)
       << ",\"expr\":" << jExpr(st->expr) << ",\"span\":" << jSpan(st->span)
       << '}';
    return os.str();
}

std::string jOp(const OpDecl& op) {
    std::ostringstream os;
    os << "{\"name\":" << jsonStr(op.name) << ",\"params\":[";
    for (std::size_t i = 0; i < op.params.size(); ++i) {
        if (i) os << ',';
        os << "{\"name\":" << jsonStr(op.params[i].name)
           << ",\"type\":" << jTypeExpr(op.params[i].type) << '}';
    }
    os << "],\"return_type\":" << jTypeExpr(op.returnType) << ",\"body\":[";
    for (std::size_t i = 0; i < op.body.size(); ++i) {
        if (i) os << ',';
        os << jStmt(op.body[i]);
    }
    os << "]}";
    return os.str();
}

std::string jGraph(const GraphDecl& g) {
    std::ostringstream os;
    os << "{\"name\":" << jsonStr(g.name) << ",\"inputs\":[";
    bool first = true;
    for (const GraphIO& io : g.ios) {
        if (io.direction != GraphIO::Direction::Input) continue;
        if (!first) os << ',';
        first = false;
        os << "{\"name\":" << jsonStr(io.name)
           << ",\"type\":" << jTypeExpr(io.type) << '}';
    }
    os << "],\"outputs\":[";
    first = true;
    for (const GraphIO& io : g.ios) {
        if (io.direction != GraphIO::Direction::Output) continue;
        if (!first) os << ',';
        first = false;
        os << "{\"name\":" << jsonStr(io.name)
           << ",\"source\":" << jExpr(io.source) << '}';
    }
    os << "],\"nodes\":[";
    for (std::size_t i = 0; i < g.nodes.size(); ++i) {
        if (i) os << ',';
        os << "{\"lhs\":[";
        for (std::size_t j = 0; j < g.nodes[i].lhs.size(); ++j) {
            if (j) os << ',';
            os << jsonStr(g.nodes[i].lhs[j]);
        }
        os << "],\"value\":" << jExpr(g.nodes[i].value) << '}';
    }
    os << "]}";
    return os.str();
}

std::string jTrain(const TrainDecl& tr) {
    std::ostringstream os;
    os << '[';
    for (std::size_t i = 0; i < tr.entries.size(); ++i) {
        if (i) os << ',';
        os << "{\"key\":" << jsonStr(tr.entries[i].key)
           << ",\"value\":" << jExpr(tr.entries[i].value) << '}';
    }
    os << ']';
    return os.str();
}

} // namespace

std::string dumpSpan(const Span& span) {
    return spanLoc(span);
}

std::string dumpExpr(const ExprPtr& expr) {
    return exprText(expr);
}

std::string dumpExpr(const Expr& expr) {
    return exprText(std::make_shared<Expr>(expr));
}

std::string exprToJson(const ExprPtr& expr) {
    return jExpr(expr);
}

std::string exprToJson(const Expr& expr) {
    return jExpr(std::make_shared<Expr>(expr));
}

std::string dumpTypeExpr(const TypeExpr& type) {
    return typeExprText(type);
}

std::string dumpProgramAst(const Program& program) {
    std::ostringstream os;
    os << "Program version=" << (program.hasVersion ? program.version : "<missing>")
       << " span=" << spanLoc(program.span) << '\n';
    for (const ImportDecl& imp : program.imports) {
        os << "  import \"" << jsonEscapeString(imp.path) << "\"";
        if (imp.hasAlias) os << " as " << imp.alias;
        os << " span=" << spanLoc(imp.span) << '\n';
    }
    for (const OpDecl& op : program.ops) os << "  op " << op.name << '\n';
    for (const ModelDecl& model : program.models) {
        os << "  model " << model.name << " span=" << spanLoc(model.span) << '\n';
        if (model.hasMeta) {
            os << "    meta {\n";
            textEntries(model.meta, os, "      ");
            os << "    }\n";
        }
        if (model.hasTokenizer) {
            os << "    tokenizer {\n";
            textEntries(model.tokenizer, os, "      ");
            os << "    }\n";
        }
        for (const TensorDecl& t : model.tensors) {
            os << "    tensor " << t.name << " : " << typeExprText(t.type);
            if (t.hasQuant) os << " quant";
            os << " span=" << spanLoc(t.span) << '\n';
        }
        for (const OpDecl& op : model.ops) os << "    op " << op.name << '\n';
        for (const GraphDecl& g : model.graphs) {
            os << "    graph " << g.name << " {\n";
            for (const GraphIO& io : g.ios) {
                if (io.direction == GraphIO::Direction::Input) {
                    os << "      input " << io.name << " : "
                       << typeExprText(io.type) << ";\n";
                } else {
                    os << "      output " << io.name << " = "
                       << exprText(io.source) << ";\n";
                }
            }
            for (const GraphNode& n : g.nodes) {
                os << "      node ";
                for (std::size_t i = 0; i < n.lhs.size(); ++i) {
                    if (i) os << ", ";
                    os << n.lhs[i];
                }
                os << " = " << exprText(n.value) << ";\n";
            }
            os << "    }\n";
        }
        if (model.hasTrain) {
            os << "    train {\n";
            for (const TrainEntry& e : model.train.entries) {
                os << "      " << e.key << " = " << exprText(e.value) << ";\n";
            }
            os << "    }\n";
        }
        for (const ConfigBlock& c : model.configs) textConfig(c, os, "    ");
    }
    return os.str();
}

std::string dumpAst(const Program& program) {
    return dumpProgramAst(program);
}

std::string astToJson(const Program& program) {
    std::ostringstream os;
    os << "{\"has_version\":" << (program.hasVersion ? "true" : "false")
       << ",\"version\":" << jsonStr(program.version) << ",\"imports\":[";
    for (std::size_t i = 0; i < program.imports.size(); ++i) {
        if (i) os << ',';
        const ImportDecl& imp = program.imports[i];
        os << "{\"path\":" << jsonStr(imp.path)
           << ",\"alias\":" << jsonStr(imp.alias)
           << ",\"has_alias\":" << (imp.hasAlias ? "true" : "false")
           << ",\"span\":" << jSpan(imp.span) << '}';
    }
    os << "],\"ops\":[";
    for (std::size_t i = 0; i < program.ops.size(); ++i) {
        if (i) os << ',';
        os << jOp(program.ops[i]);
    }
    os << "],\"models\":[";
    for (std::size_t mi = 0; mi < program.models.size(); ++mi) {
        if (mi) os << ',';
        const ModelDecl& m = program.models[mi];
        os << "{\"name\":" << jsonStr(m.name)
           << ",\"span\":" << jSpan(m.span)
           << ",\"has_meta\":" << (m.hasMeta ? "true" : "false")
           << ",\"meta\":" << (m.hasMeta ? jEntries(m.meta) : "{}")
           << ",\"has_tokenizer\":"
           << (m.hasTokenizer ? "true" : "false")
           << ",\"tokenizer\":"
           << (m.hasTokenizer ? jEntries(m.tokenizer) : "{}")
           << ",\"tensors\":[";
        for (std::size_t ti = 0; ti < m.tensors.size(); ++ti) {
            if (ti) os << ',';
            os << jTensor(m.tensors[ti]);
        }
        os << "],\"ops\":[";
        for (std::size_t oi = 0; oi < m.ops.size(); ++oi) {
            if (oi) os << ',';
            os << jOp(m.ops[oi]);
        }
        os << "],\"graphs\":[";
        for (std::size_t gi = 0; gi < m.graphs.size(); ++gi) {
            if (gi) os << ',';
            os << jGraph(m.graphs[gi]);
        }
        os << "],\"has_train\":" << (m.hasTrain ? "true" : "false")
           << ",\"train\":" << (m.hasTrain ? jTrain(m.train) : "[]")
           << ",\"configs\":[";
        for (std::size_t ci = 0; ci < m.configs.size(); ++ci) {
            if (ci) os << ',';
            os << jConfig(m.configs[ci]);
        }
        os << "]}";
    }
    os << "]}";
    return os.str();
}

std::string programToJson(const Program& program) {
    return astToJson(program);
}

} // namespace qwan::compiler::frontend
