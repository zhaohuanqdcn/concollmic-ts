
### Technical summary on how tree-sitter instrumenter

- Finds basic blocks via per-language node mappings (functions/methods, if/else, loops, switch arms; normalizes single-statement bodies by adding braces).
- Inserts one active enter print per block to stderr and one commented exit marker in source for static pairing:
  - Runtime print: `fprintf(stderr, "[{relpath}] enter {func_name} {bb_id}\n");`
  - Commented marker: `// fprintf(stderr, "[{relpath}] exit {func_name} {bb_id}\n");`
- Emits the same trace format as before (ConcoLLMic’s `FILE_TRACE_PATTERN`), so the “run” phase, coverage, and agents require no changes.
- Assigns deterministic per-function block IDs by sorting blocks by source order; adds `#include <stdio.h>` only when edits are made.

Algorithm for identifying basic blocks fron tree-sitter syntax tree:
1. Get function definitions, mark whole function as its basic block
2. For each function, identify control flow node from outside to inside, create basic block for each
3. Nested block is fine, just ensure the enter/exit orders match

Finding node of insertion for various statements:
- `if-elif-else`: find `consequence`/`alternative` which can be `compound_statement` (likely) / `expression_statement` / `else_clause` (C/Java) or `block` / `elif_clause` / `else_clause` (Python).
- `switch-case`: find `case_statement` inside `body` of `switch_statement` (C) or `case_clause` (Python).
- `for-loop`: find `body` inside `for_statement` (C/Python) or `block` (Java).
- `while-loop`: find `body` inside `while_statement` (C/Python) or `block` (Java).
- `try-except-finally`: find `body` (Java) or `block` / `except_clause` / `finally_clause` (Python).

Handling various block styles:
- **C-Style Braced**: Body is a `compound_statement` starting with `{\n` and ending with `\indent}`. Enter after `{`, exit before `}` with indent.
- **Python Indentation**: Body is a `block` where start/end are determined by indentation. Uses the node’s `start_point[1]` column to detect indentation level.
  - Runtime print: `sys.stderr.write("[{relpath}] enter {func_name} {bb_id}\n")`
  - Marker: `# sys.stderr.write("[{relpath}] exit {func_name} {bb_id}\n")`
- **Braceless Statement**: Body is an `expression_statement` or single statement without braces. The instrumenter wraps the node in braces `{ \n enter; stmt; \n exit; \n }` to ensure trace parity.
- **One-line Braced**: Body is `{ stmt(s) }` in one line. Enter after `{` and exit before `}`.
- **Switch-Case**: Body starts with `case VAL:`. Enter in a new line after the colon, exit in a new line after the case logic ends.

Try code snippets with tree-sitter playground https://tree-sitter.github.io/tree-sitter/7-playground.html
