// QWAN compiler frontend — deterministic AST dump / serialization helpers.
// C++17 standard library only.
#pragma once

#include "ast.hpp"
#include "source.hpp"

#include <string>

namespace qwan::compiler::frontend {

std::string dumpSpan(const Span& span);
std::string dumpExpr(const ExprPtr& expr);
std::string dumpExpr(const Expr& expr);
std::string dumpProgramAst(const Program& program);
std::string dumpAst(const Program& program);
std::string astToJson(const Program& program);
std::string programToJson(const Program& program);
std::string exprToJson(const ExprPtr& expr);
std::string exprToJson(const Expr& expr);
std::string dumpTypeExpr(const TypeExpr& type);

} // namespace qwan::compiler::frontend
