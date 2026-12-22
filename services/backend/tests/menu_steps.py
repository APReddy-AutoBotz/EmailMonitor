"""Read the screen journeys as they were written before the main menu got page tabs.

`open_screen(page, "Jobs")` replaced `activate(page, <the "Jobs" button>)` and nothing
else. Turning it back lets the frozen journeys keep their original hashes, so any other
change to a step still fails.
"""

import ast


class _DirectButtons(ast.NodeTransformer):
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
