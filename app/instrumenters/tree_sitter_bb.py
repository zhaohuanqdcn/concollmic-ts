import os
import re
from collections import defaultdict
from dataclasses import dataclass
import traceback
from typing import Optional, TypedDict
from tree_sitter import Language, Node, Parser, Query
from tree_sitter_languages import get_language

C_QUERIES = '''
(function_definition body: (compound_statement) @function-body)
(if_statement
    consequence: (_) @if-body
    alternative: (else_clause (_) @else-body)?
)
(case_statement) @case
(for_statement body: (_) @for-body)
(while_statement body: (_) @while-body)
(do_statement body: (_) @do-body)
'''

RUST_QUERIES = '''
(function_item body: (block) @function-body)
(if_expression consequence: (block) @if-body)
(if_expression alternative: (else_clause (block) @else-body))
(for_expression body: (block) @for-body)
(while_expression body: (block) @while-body)
(loop_expression body: (block) @loop-body)
(match_arm value: (_) @match-arm)
'''

PYTHON_QUERIES = '''
(function_definition body: (block) @function-body)
(if_statement consequence: (block) @if-body)
(if_statement alternative: (else_clause body: (block) @else-body))
(elif_clause consequence: (block) @elif-body)
(for_statement body: (block) @for-body)
(while_statement body: (block) @while-body)
(try_statement body: (block) @try-body)
(except_clause (block) @except-body)
(finally_clause (block) @finally-body)
(with_statement body: (block) @with-body)
(case_clause consequence: (block) @case-body)
'''

LANGUAGES = {
    "c": {
        "extensions": [".c"],
        "language": get_language("c"),
        "function_query": "(function_definition) @f",
        "block_queries": C_QUERIES,
        "head_query": "(translation_unit (preproc_include) @inc)",
        "print_statement": r'fprintf(stderr, "[{relpath}] enter {func_name} {bb_id}\n");',
        "commented_print_statement": r'// fprintf(stderr, "[{relpath}] exit {func_name} {bb_id}\n");',
        "header": "#include <stdio.h>",
        "header_pattern": rb"#\s*include\s*<stdio\.h>",
    },
    "cpp": {
        "extensions": [".cpp", ".cc", ".cxx"],
        "language": get_language("cpp"),
        "function_query": "(function_definition) @f",
        "head_query": "(translation_unit (preproc_include) @inc)",
        "block_queries": C_QUERIES,
        "print_statement": r'fprintf(stderr, "[{relpath}] enter {func_name} {bb_id}\n");',
        "commented_print_statement": r'// fprintf(stderr, "[{relpath}] exit {func_name} {bb_id}\n");',
        "header": "#include <stdio.h>",
        "header_pattern": rb"#\s*include\s*<(stdio\.h|cstdio)>",
    },
    "rust": {
        "extensions": [".rs"],
        "language": get_language("rust"),
        "function_query": "(function_item) @f",
        "block_queries": RUST_QUERIES,
        "head_query": None,
        "print_statement": 'eprintln!("[{relpath}] enter {func_name} {bb_id}");',
        "commented_print_statement": '// eprintln!("[{relpath}] exit {func_name} {bb_id}");',
        "header": None,
    },
    "java": {
        "extensions": [".java"],
        "language": get_language("java"),
        "function_query": """
            (method_declaration) @f
            (constructor_declaration) @f
        """,
        "block_queries": """
            (method_declaration body: (block) @block) @function
            (constructor_declaration body: (constructor_body) @block) @function
            (if_statement consequence: (block) @block) @if
            (if_statement consequence: (_) @block.single) @if.single
            (if_statement alternative: (else_clause (block) @block)) @else
            (if_statement alternative: (else_clause (_) @block.single)) @else.single
            (for_statement body: (block) @block) @loop
            (for_statement body: (_) @block.single) @loop.single
            (while_statement body: (block) @block) @loop
            (while_statement body: (_) @block.single) @loop.single
            (do_statement body: (block) @block) @loop
            (do_statement body: (_) @block.single) @loop.single
            (switch_block_statement_group) @case
            (try_statement body: (block) @block) @try
            (catch_clause body: (block) @block) @catch
            (finally_clause body: (block) @block) @finally
        """,
        "print_statement": r'System.err.printf("[{relpath}] enter {func_name} {bb_id}\n");',
        "commented_print_statement": r'// System.err.printf("[{relpath}] exit {func_name} {bb_id}\n");',
        "header": None,
    },
    "python": {
        "extensions": [".py"],
        "language": get_language("python"),
        "function_query": "(function_definition) @f",
        "block_queries": PYTHON_QUERIES,
        "head_query": "(module (import_statement) @imp) (module (import_from_statement) @imp)",
        "print_statement": r'sys.stderr.write("[{relpath}] enter {func_name} {bb_id}\n")',
        "commented_print_statement": r'# sys.stderr.write("[{relpath}] exit {func_name} {bb_id}\n")',
        "header": "import sys",
    },
}

@dataclass
class Edit:
    offset: int
    text: str
    priority: int  # higher priority edits are applied later

@dataclass
class BasicBlock:
    node: Node
    text: str
    bb_id: int
    bb_type: str
    func_name: str
    file_name: str
    lang: str

    def __init__(self, node: Node, content: bytes, bb_id: int, bb_type: str, 
                 func_name: str, file_name: str, lang: str):
        self.node = node
        # latin-1: never fails, keeps byte offsets
        self.text = content[node.start_byte:node.end_byte].decode('latin-1')
        self.next_byte = content[node.end_byte:node.end_byte + 1]
        self.bb_id = bb_id
        self.bb_type = bb_type
        self.func_name = func_name
        self.file_name = file_name
        self.lang = lang
    
    def enter(self) -> str:
        lang = self.lang
        fmt = LANGUAGES[lang]["print_statement"]
        return fmt.format(relpath=self.file_name, func_name=self.func_name, bb_id=self.bb_id)
    
    def exit(self) -> str:
        lang = self.lang
        fmt = LANGUAGES[lang]["commented_print_statement"]
        return fmt.format(relpath=self.file_name, func_name=self.func_name, bb_id=self.bb_id)
    
    @property
    def new_text(self) -> str:
        enter_stmt = self.enter()
        exit_stmt = self.exit()
        # handle different block style and indentation
        node_type = self.node.type
        if node_type == 'compound_statement':
            # C-family curly-brace block
            assert self.text[0] == '{', "expected compound_statement starting with {"
            assert self.text[-1] == '}', "expected compound_statement ending with }"
            blank_left = self.text.lstrip('{\n')
            indent = blank_left[:len(self.text)-len(blank_left)]
            return f"{{\n{indent}{enter_stmt}\n" + blank_left.rstrip('}\n') + f"\n{indent}{exit_stmt}\n}}"
        elif node_type == 'case_statement':
            lines = self.text.split('\n')
            if len(lines) <= 1 or lines[1].strip() == 'break;':
                # empty or fall-through case block, skip
                return self.text
            indent = lines[1][len(lines[1]) - len(lines[1].lstrip())]
            return f"{lines[0]}\n{indent}{enter_stmt}\n" + "\n".join(lines[1:]) + f"\n{indent}{exit_stmt}"
        elif node_type == 'block' and self.lang == 'python':
            # Python block with indentation
            # Use column position to determine indentation
            start_col = self.node.start_point[1]
            indent = ' ' * start_col
            # Insert enter at start, exit at end
            return f"{enter_stmt}\n{indent}{self.text}\n{indent}{exit_stmt}"
        else:
            # single stmt, likely only in C/C++/Java, need to wrap with braces
            assert self.text.strip().count('\n') == 0, "expected single line statement"
            return f"{{\n\t{enter_stmt}\n\t{self.text}\n\t{exit_stmt}\n}}"

    @property
    def insertions(self) -> list[Edit]:
        """
        Returns a list of Edits. 
        Priority ensures that if multiple blocks share a boundary, 
        outer blocks wrap inner blocks correctly.
        """
        enter_stmt = self.enter()
        exit_stmt = self.exit()
        node_type = self.node.type
        
        edits = []

        if node_type == 'compound_statement' or (node_type == 'block' and self.lang != 'python'):
            # Braced { ... } block (C, C++, Java, Rust)
            # Logic: Insert AFTER the opening '{' and BEFORE the closing '}'
            lines = self.text.split('\n')
            indent = ""
            if len(lines) > 1:
                last_line = lines[-1]
                indent = last_line[:len(last_line) - len(last_line.lstrip())]

            inner_after_open = self.text[1:]
            enter_suffix = "" if inner_after_open.startswith(('\n', '\r')) else f"\n{indent}\t"
            edits.append(Edit(
                offset=self.node.start_byte + 1,
                text=f"\n{indent}\t{enter_stmt}{enter_suffix}",
                priority=1 # Lower priority (inner) processed first in desc sort, so appears last
            ))

            inner_before_close = self.text[:-1]
            has_own_closing_line = len(lines) > 1 and lines[-1].strip() == '}'
            exit_prefix = "" if inner_before_close.endswith(('\n', '\r')) or has_own_closing_line else "\n"
            edits.append(Edit(
                offset=self.node.end_byte - 1,
                text=f"{exit_prefix}{indent}\t{exit_stmt}\n{indent}",
                priority=0
            ))

        elif node_type == 'case_statement':
            # C/C++ case or default statement
            colon = next((c for c in self.node.children if c.type == ':'), None)
            if colon is None:
                return edits
            body_nodes = [
                c for c in self.node.children
                if c.start_byte >= colon.end_byte and c.is_named and c.type != 'comment'
            ]
            # Skip empty/fall-through cases or break-only cases
            if not body_nodes:
                return edits
            if len(body_nodes) == 1 and body_nodes[0].type == 'break_statement':
                return edits

            lines = self.text.split('\n')
            indent = "\t"
            if len(lines) > 1:
                for line in lines[1:]:
                    if line.strip():
                        indent = line[:len(line) - len(line.lstrip())]
                        break

            after_colon_offset = colon.end_byte - self.node.start_byte
            after_colon = self.text[after_colon_offset:]
            enter_suffix = "" if after_colon.startswith(('\n', '\r')) else f"\n{indent}"
            edits.append(Edit(
                offset=colon.end_byte,
                text=f"\n{indent}{enter_stmt}{enter_suffix}",
                priority=1
            ))
            edits.append(Edit(
                offset=self.node.end_byte,
                # keep same-line code out of the comment
                text=f"\n{indent}{exit_stmt}" + ("" if self.next_byte in (b"\n", b"\r") else "\n"),
                priority=0
            ))

        elif node_type == 'block' and self.lang == 'python':
            # Python block with indentation
            # The block's start_byte is at the first character of the first statement
            # (after the indentation of that line). We need to determine the indentation
            # by looking at the column position.
            start_col = self.node.start_point[1]  # Column of first character
            indent = ' ' * start_col
            
            # Edit 1: Enter statement - insert at start of block
            # Insert: enter_stmt + newline + indentation (so original content stays indented)
            edits.append(Edit(
                offset=self.node.start_byte,
                text=f"{enter_stmt}\n{indent}",
                priority=1
            ))
            # Edit 2: Exit statement - insert at end of block
            # Insert: newline + indentation + exit_stmt
            edits.append(Edit(
                offset=self.node.end_byte,
                text=f"\n{indent}{exit_stmt}",
                priority=0
            ))
        else:
            # Single statement (e.g. if(x) stmt;)
            # Logic: We must WRAP it in braces.
            # Insert "{" BEFORE node, and "}" AFTER node.
            edits.append(Edit(
                offset=self.node.start_byte,
                text=f"{{\n\t{enter_stmt}\n\t",
                priority=2 # Higher priority (outer) processed last in desc sort, so appears first
            ))
            edits.append(Edit(
                offset=self.node.end_byte,
                text=f"\n\t{exit_stmt}\n}}",
                priority=0
            ))
            
        return edits


class TreeSitterInstrumenter:
    # Language-specific function name patterns to skip during instrumentation
    # These are common built-in methods, setup routines, and framework noise
    SKIP_FUNCTION_PATTERNS = {
        'python': {
            # Dunder/magic methods (class initialization and built-in protocols)
            '__init__', '__new__', '__del__', '__repr__', '__str__', '__bytes__',
            '__format__', '__hash__', '__bool__', '__dir__', '__sizeof__',
            '__setattr__', '__getattr__', '__getattribute__', '__delattr__',
            '__get__', '__set__', '__delete__', '__set_name__',
            '__init_subclass__', '__prepare__', '__instancecheck__', '__subclasscheck__',
            '__call__', '__len__', '__length_hint__', '__getitem__', '__setitem__',
            '__delitem__', '__missing__', '__iter__', '__next__', '__reversed__',
            '__contains__', '__add__', '__sub__', '__mul__', '__matmul__', '__truediv__',
            '__floordiv__', '__mod__', '__divmod__', '__pow__', '__lshift__', '__rshift__',
            '__and__', '__xor__', '__or__', '__radd__', '__rsub__', '__rmul__',
            '__enter__', '__exit__', '__await__', '__aiter__', '__anext__',
            '__aenter__', '__aexit__', '__class_getitem__',
            # Additional common dunder patterns
            '__prepare_class__', '__promise__', '__wrapper__', '__wrapped__',
            # Common internal/private methods (single underscore prefix)
            '_setup', '_compile', '_make_id', '_lazy_re_compile',
            # Common decorator/wrapper patterns
            'wrapper', 'inner', 'decorator', 'wrapped',
        },
        'java': {

        },
        'c': {

        },
        'cpp': {
            
        },
        'rust': {

        },
    }
    
    def __init__(self, src_dir, out_dir, exclude_dirs=None, instr_languages=None):
        self.src_dir = os.path.abspath(src_dir)
        self.out_dir = os.path.abspath(out_dir)
        self.exclude_dirs = [os.path.abspath(d) for d in (exclude_dirs or [])]
        self.instr_languages = instr_languages or ["c", "cpp", "java", "rust"]
        self.language_configs = {lang: LANGUAGES[lang] for lang in self.instr_languages if lang in LANGUAGES}
        self.parsers = {}
        for lang, config in self.language_configs.items():
            parser = Parser()
            parser.set_language(config["language"])
            self.parsers[lang] = parser

    def find_source_files(self):
        source_files = []
        for lang, config in self.language_configs.items():
            for ext in config["extensions"]:
                for root, dirs, files in os.walk(self.src_dir, topdown=True):
                    dirs[:] = [d for d in dirs if os.path.join(root, d) not in self.exclude_dirs]
                    for file in files:
                        if file.endswith(ext):
                            source_files.append((lang, os.path.join(root, file)))
        return source_files
    
    def _get_declarator_name(self, declarator_node: Node) -> Optional[str]:
        """Extract name from declarator node"""
        for child in declarator_node.children:
            if child.type.endswith('identifier'):
                text = child.text
                return text.decode() if isinstance(text, bytes) else text
            elif child.type.endswith('declarator'):
                return self._get_declarator_name(child)
        return None

    def extract_function_name(self, node: Node) -> Optional[str]:
        """Extract function name from function definition node"""
        if node.type in ('function_item', 'method_declaration', 'constructor_declaration'):
            name_node = node.child_by_field_name('name')
            if name_node is not None:
                text = name_node.text
                return text.decode() if isinstance(text, bytes) else text
        if node.type in ('function_definition', 'method_definition', 'function_item'):
            # the return type may also be an identifier
            declarator = node.child_by_field_name('declarator')
            if declarator is not None and declarator.type.endswith('declarator'):
                return self._get_declarator_name(declarator)
            # Navigate to declarator or identifier
            for child in node.children:
                if child.type.endswith('declarator'):
                    return self._get_declarator_name(child)
                elif child.type.endswith('identifier'):
                    text = child.text
                    return text.decode() if isinstance(text, bytes) else text
        return None

    def get_function_node(self, node: Node) -> Optional[Node]:
        """Traverse up to find the enclosing function definition node"""
        current = node
        while current:
            if current.type in ('function_definition', 'function_item', 'method_declaration', 'constructor_declaration'):
                return current
            current = current.parent
        return None

    def _is_empty_block(self, node: Node, lang: str) -> bool:
        """Check if a braced block has no executable statements/expressions."""
        if node.type == 'compound_statement' or (node.type == 'block' and lang != 'python'):
            return not any(
                c.is_named and c.type not in ('comment', 'line_comment', 'block_comment')
                for c in node.children
            )
        return False

    def _is_in_rust_const_context(self, node: Node, func_node: Optional[Node]) -> bool:
        """Check if a Rust node is inside a const fn, const item, static item, or const block."""
        if func_node is not None and func_node.type == 'function_item':
            for child in func_node.children:
                if child.type == 'function_modifiers':
                    if any(mod.type == 'const' for mod in child.children):
                        return True
        current = node
        while current:
            if current.type in ('const_item', 'static_item', 'const_block'):
                return True
            current = current.parent
        return False
    
    def should_skip_function(self, func_name: str, lang: str) -> bool:
        """
        Determine if a function should be skipped based on its name and language.
        Returns True if the function matches skip patterns.
        """
        if not func_name or func_name == "global":
            return False  # Don't skip global scope
        
        skip_set = self.SKIP_FUNCTION_PATTERNS.get(lang, set())
        
        # Check exact match
        if func_name in skip_set:
            return True
        
        return False

    @staticmethod
    def _in_macro_line(content: bytes, offset: int) -> bool:
        """True if offset is inside a multi-line preprocessor directive."""
        continued = re.compile(rb"\\[ \t]*\r?$")
        start = content.rfind(b"\n", 0, offset) + 1
        end = content.find(b"\n", offset)
        in_chain = bool(continued.search(content[start:end if end >= 0 else len(content)]))
        while start > 0:
            prev = content.rfind(b"\n", 0, start - 1) + 1
            if not continued.search(content[prev:start - 1]):
                break
            start, in_chain = prev, True
        return in_chain and re.match(rb"[ \t]*#", content[start:start + 64]) is not None

    def instrument_file(self, lang, filepath):
        relpath = os.path.relpath(filepath, self.out_dir).replace("\\", "/")
        with open(filepath, "rb") as f: content = f.read()

        parser = self.parsers[lang]
        config = self.language_configs[lang]
        tree = parser.parse(content)
        
        block_q: Query = config["language"].query(config["block_queries"])
        block_captures = block_q.captures(tree.root_node)
        func_bb_counter = defaultdict(int)
        seen_spans = set()
        all_edits = []
        for node, bb_type in block_captures:
            span = (node.start_byte, node.end_byte)
            if span in seen_spans:
                continue

            # MISSING node from a parse error
            if node.start_byte == node.end_byte:
                continue

            if node.type in ('if_statement', 'comment', 'line_comment', 'block_comment'):
                continue

            # macro body tree-sitter parsed as code
            if lang in ('c', 'cpp') and any(self._in_macro_line(content, n.start_byte) for n in (node, node.parent) if n):
                continue

            if self._is_empty_block(node, lang):
                continue

            func_node = self.get_function_node(node)
            if lang == 'rust' and self._is_in_rust_const_context(node, func_node):
                continue

            func_name = self.extract_function_name(func_node) if func_node else "global"
            
            # Skip instrumentation for filtered functions
            if self.should_skip_function(func_name, lang):
                continue

            next_bb_id = func_bb_counter[func_name] + 1
            bb = BasicBlock(node, content, next_bb_id, bb_type, func_name, relpath, lang)
            edits = bb.insertions
            if not edits:
                continue

            seen_spans.add(span)
            func_bb_counter[func_name] = next_bb_id
            all_edits.extend(edits)

        # Insert header/import only when edits were actually made and header isn't already present
        header = config.get("header")
        head_query = config.get("head_query")
        header_pattern = config.get("header_pattern")
        if all_edits and header:
            head_captures = []
            if head_query:
                head_q: Query = config["language"].query(head_query)
                head_captures = head_q.captures(tree.root_node)
            # only top-level includes before the first trace count
            first_edit = min(e.offset for e in all_edits)
            head_captures = [(n, c) for n, c in head_captures if n.end_byte <= first_edit]
            already_has_header = bool(header_pattern and any(re.search(header_pattern, n.text) for n, _ in head_captures))
            if not already_has_header:
                if head_captures:
                    last_include = head_captures[-1][0]
                    all_edits.append(Edit(last_include.end_byte, "\n" + header + "\n", priority=10))
                else:
                    all_edits.append(Edit(0, header + "\n", priority=10))

        # Sort Edits
        # Key to nesting: Sort by Offset Descending.
        # If offsets are equal, use priority to determine which wrapper goes outside.
        all_edits.sort(key=lambda x: (x.offset, x.priority), reverse=True)
        new_content = content
        
        for edit in all_edits:
            # Split, insert, join
            prefix = new_content[:edit.offset]
            suffix = new_content[edit.offset:]
            # Ensure text is bytes
            insert_bytes = edit.text.encode('utf-8')
            new_content = prefix + insert_bytes + suffix

        with open(filepath, "wb") as f: f.write(new_content)
        return True

    def instrument(self):
        source_files = self.find_source_files()
        instrumented_files = []
        for lang, filepath in source_files:
            try:
                if self.instrument_file(lang, filepath):
                    instrumented_files.append(os.path.relpath(filepath, self.out_dir))
            except Exception as e:
                print(f"failed to instrument {filepath}: {e}")
                traceback.print_exc()
        return instrumented_files

if __name__ == "__main__":
    print("this script is not meant to be run directly.")
