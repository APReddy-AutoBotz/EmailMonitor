"""Read the screen journeys as they were written before the main menu got page tabs.

`open_screen(page, "Jobs")` replaced `activate(page, <the "Jobs" button>)` and the
empty Home page got a new sentence. Turning both back lets the frozen journeys keep
their original hashes, so any other change to a step still fails.
"""

import ast

NEW_EMPTY_HOME = "No searches yet. Start one to find your first authors."
OLD_EMPTY_HOME = "No jobs yet. Create a bounded extraction plan."


class _DirectButtons(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.Constant:
        if node.value != NEW_EMPTY_HOME:
            return node
        return ast.copy_location(ast.Constant(OLD_EMPTY_HOME), node)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        if not (isinstance(node.func, ast.Name) and node.func.id == "open_screen"):
            return node
        page, screen = node.args
        assert not node.keywords and isinstance(screen, ast.Constant)
        template = "activate(page, page.get_by_role('button', name=NAME, exact=True))"
        call = ast.parse(template.replace("NAME", repr(screen.value)), mode="eval").body
        assert ast.unparse(page) == "page"
        for child in ast.walk(call):
            ast.copy_location(child, node)
        return call


def direct_buttons[Node: ast.AST](tree: Node) -> Node:
    changed = _DirectButtons().visit(tree)
    assert isinstance(changed, type(tree))
    return changed
