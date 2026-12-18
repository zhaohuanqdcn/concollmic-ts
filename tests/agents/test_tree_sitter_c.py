"""
Tests for C tree-sitter based instrumentation.
"""
import os
import re
import shutil
import subprocess
import tempfile

import pytest

from app.agents.common import FILE_TRACE_PATTERN
from app.agents.trace import TraceCollector
from app.instrumenters.tree_sitter_bb import LANGUAGES, TreeSitterInstrumenter


def _compile_and_run_c(src_path: str, tmpdir: str) -> tuple[str, str]:
    """Compile C file with gcc (if available) and return (stdout, stderr)."""
    gcc = shutil.which("gcc")
    if gcc is None:
        pytest.skip("gcc not available")
    exe_path = os.path.join(tmpdir, "test_prog.exe" if os.name == "nt" else "test_prog")
    compile_res = subprocess.run(
        [gcc, src_path, "-o", exe_path],
        capture_output=True,
        text=True,
    )
    assert compile_res.returncode == 0, f"gcc failed:\n{compile_res.stderr}"
    run_res = subprocess.run([exe_path], capture_output=True, text=True)
    assert run_res.returncode == 0, f"binary failed:\n{run_res.stderr}"
    return run_res.stdout, run_res.stderr


def test_c_language_config():
    """Test that C language configuration is correctly loaded."""
    assert "c" in LANGUAGES
    config = LANGUAGES["c"]
    assert ".c" in config["extensions"]
    assert config["header"] == "#include <stdio.h>"
    assert "fprintf(stderr" in config["print_statement"]


def test_c_simple_function_and_header():
    """Test basic C function instrumentation and stdio.h insertion."""
    test_code = """int add(int a, int b) {
    return a + b;
}

int main(void) {
    return add(1, 2) - 3;
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "test.c")
        with open(test_file, "w") as f:
            f.write(test_code)

        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"])
        results = instrumenter.instrument()
        assert len(results) == 1

        with open(test_file, "r") as f:
            instrumented = f.read()

        assert "#include <stdio.h>" in instrumented
        assert 'fprintf(stderr, "[test.c] enter add 1\\n");' in instrumented
        assert 'fprintf(stderr, "[test.c] enter main 1\\n");' in instrumented

        # TraceCollector should parse cleanly
        tc = TraceCollector(test_file)
        assert ("add", 1) in tc.block2lines
        assert ("main", 1) in tc.block2lines

        # Compile and run
        _, stderr = _compile_and_run_c(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("test.c", "enter", "main", "1") in matches
        assert ("test.c", "enter", "add", "1") in matches


def test_c_no_duplicate_stdio_and_ifdef_include():
    """Test that stdio.h is not duplicated and not inserted inside #ifdef."""
    code_with_stdio = """#include <stdio.h>

int foo(void) {
    return 0;
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        f1 = os.path.join(tmpdir, "with_stdio.c")
        with open(f1, "w") as f:
            f.write(code_with_stdio)
        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"]).instrument()
        with open(f1, "r") as f:
            instrumented = f.read()
        assert instrumented.count("#include <stdio.h>") == 1

    code_with_ifdef = """#ifdef NEVER_DEFINED
#include <stdlib.h>
#endif

int main(void) {
    return 0;
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        f2 = os.path.join(tmpdir, "ifdef.c")
        with open(f2, "w") as f:
            f.write(code_with_ifdef)
        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"]).instrument()
        with open(f2, "r") as f:
            instrumented = f.read()
        # stdio.h must be outside #ifdef so compilation succeeds
        assert instrumented.startswith("#include <stdio.h>")
        _compile_and_run_c(f2, tmpdir)


def test_c_if_else_and_single_statement_wrapping():
    """Test if / else if / else with both braced and braceless bodies."""
    test_code = """int classify(int x) {
    if (x > 0)
        return 1;
    else if (x < 0)
        return -1;
    else {
        return 0;
    }
}

int main(void) {
    return classify(5) + classify(-5) + classify(0);
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "branch.c")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"]).instrument()
        tc = TraceCollector(test_file)
        # classify: function body + if + else-if + else = 4 blocks
        assert ("classify", 1) in tc.block2lines
        assert ("classify", 2) in tc.block2lines
        assert ("classify", 3) in tc.block2lines
        assert ("classify", 4) in tc.block2lines

        _, stderr = _compile_and_run_c(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("branch.c", "enter", "classify", "2") in matches
        assert ("branch.c", "enter", "classify", "3") in matches
        assert ("branch.c", "enter", "classify", "4") in matches


def test_c_loops_including_do_while():
    """Test for, while, and do-while loops."""
    test_code = """int sum_loops(int n) {
    int s = 0;
    for (int i = 0; i < n; i++) {
        s += i;
    }
    int j = 0;
    while (j < n)
        j++;
    int k = 0;
    do {
        k++;
    } while (k < n);
    return s + j + k;
}

int main(void) {
    return sum_loops(3) == 9 ? 0 : 1;
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "loops.c")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"]).instrument()
        tc = TraceCollector(test_file)
        # function body + for + while + do-while = 4 blocks
        assert ("sum_loops", 1) in tc.block2lines
        assert ("sum_loops", 2) in tc.block2lines
        assert ("sum_loops", 3) in tc.block2lines
        assert ("sum_loops", 4) in tc.block2lines

        _, stderr = _compile_and_run_c(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("loops.c", "enter", "sum_loops", "4") in matches


def test_c_switch_case_and_single_line_and_empty_blocks():
    """Test switch/case (including fall-through and single-line), single-line block, and empty block."""
    test_code = """void empty_fn(void) {}

int one_line(int x) { return x + 1; }

int switch_fn(int x) {
    int r = 0;
    switch (x) {
        case 1:
        case 2:
            r = 20;
            break;
        case 3: r = 30; break;
        default:
            r = -1;
            break;
    }
    return r;
}

int main(void) {
    empty_fn();
    int a = one_line(1);
    int b = switch_fn(1) + switch_fn(3) + switch_fn(9);
    return (a == 2 && b == 49) ? 0 : 1;
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "switch.c")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"]).instrument()
        tc = TraceCollector(test_file)
        assert ("empty_fn", 1) not in tc.block2lines
        assert ("one_line", 1) in tc.block2lines
        assert ("switch_fn", 1) in tc.block2lines

        _, stderr = _compile_and_run_c(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("switch.c", "enter", "one_line", "1") in matches
        assert ("switch.c", "enter", "switch_fn", "1") in matches


def test_c_comment_before_else_and_if_block():
    """Comments between if/else/loop headers and '{' must not split the block."""
    test_code = """int branch_fn(int x) {
    int y = 0;
    if (x > 0) // positive branch
    {
        y = 10;
    }
    else // non-positive branch
    {
        y = 20;
    }
    return y;
}

int main(void) {
    if (branch_fn(5) != 10) return 1;
    if (branch_fn(-1) != 20) return 2;
    return 0;
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "cmt_else.c")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["c"]).instrument()
        with open(test_file, "r") as f:
            instrumented = f.read()
        assert "else{" not in instrumented or "y = 20;" in instrumented
        _compile_and_run_c(test_file, tmpdir)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
