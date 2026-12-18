"""
Tests for Rust tree-sitter based instrumentation.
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


def _compile_and_run_rust(src_path: str, tmpdir: str) -> tuple[str, str]:
    """Compile Rust file with rustc (if available) and return (stdout, stderr)."""
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("rustc not available")
    exe_path = os.path.join(tmpdir, "test_prog.exe" if os.name == "nt" else "test_prog")
    compile_res = subprocess.run(
        [rustc, src_path, "-o", exe_path],
        capture_output=True,
        text=True,
    )
    assert compile_res.returncode == 0, f"rustc failed:\n{compile_res.stderr}"
    run_res = subprocess.run([exe_path], capture_output=True, text=True)
    assert run_res.returncode == 0, f"binary failed:\n{run_res.stderr}"
    return run_res.stdout, run_res.stderr


def test_rust_language_config():
    """Test that Rust language configuration is correctly loaded."""
    assert "rust" in LANGUAGES
    config = LANGUAGES["rust"]
    assert config["extensions"] == [".rs"]
    assert config["header"] is None
    assert "eprintln!" in config["print_statement"]


def test_rust_simple_function_and_expression_return():
    """Test Rust function instrumentation preserves implicit tail-expression return values."""
    test_code = """fn add(a: i32, b: i32) -> i32 {
    a + b
}

fn one_line(x: i32) -> i32 { x * 2 }

fn main() {
    let r = add(3, one_line(4));
    assert_eq!(r, 11);
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "test.rs")
        with open(test_file, "w") as f:
            f.write(test_code)

        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["rust"])
        results = instrumenter.instrument()
        assert len(results) == 1

        with open(test_file, "r") as f:
            instrumented = f.read()

        assert 'eprintln!("[test.rs] enter add 1");' in instrumented
        assert 'eprintln!("[test.rs] enter one_line 1");' in instrumented
        assert 'eprintln!("[test.rs] enter main 1");' in instrumented

        tc = TraceCollector(test_file)
        assert ("add", 1) in tc.block2lines
        assert ("one_line", 1) in tc.block2lines
        assert ("main", 1) in tc.block2lines

        _, stderr = _compile_and_run_rust(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("test.rs", "enter", "add", "1") in matches
        assert ("test.rs", "enter", "one_line", "1") in matches
        assert ("test.rs", "enter", "main", "1") in matches


def test_rust_if_else_and_if_let():
    """Test if / else if / else expressions and if-let."""
    test_code = """fn classify(x: i32) -> i32 {
    let res = if x > 0 {
        1
    } else if x < 0 {
        -1
    } else {
        0
    };
    if let Some(v) = Some(res) {
        v
    } else {
        99
    }
}

fn main() {
    assert_eq!(classify(5), 1);
    assert_eq!(classify(-3), -1);
    assert_eq!(classify(0), 0);
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "branch.rs")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["rust"]).instrument()
        tc = TraceCollector(test_file)
        # fn body + if + else if + else + if let + else = 6 blocks
        for i in range(1, 7):
            assert ("classify", i) in tc.block2lines

        _, stderr = _compile_and_run_rust(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("branch.rs", "enter", "classify", "2") in matches
        assert ("branch.rs", "enter", "classify", "3") in matches
        assert ("branch.rs", "enter", "classify", "4") in matches


def test_rust_loops():
    """Test for, while, while-let, and loop expressions."""
    test_code = """fn run_loops(n: i32) -> i32 {
    let mut sum = 0;
    for i in 0..n {
        sum += i;
    }
    let mut w = 0;
    while w < n {
        w += 1;
    }
    let mut c = 0;
    loop {
        c += 1;
        if c >= n {
            break;
        }
    }
    let mut opt = Some(1);
    while let Some(v) = opt {
        sum += v;
        opt = None;
    }
    sum + w + c
}

fn main() {
    assert_eq!(run_loops(3), 10);
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "loops.rs")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["rust"]).instrument()
        tc = TraceCollector(test_file)
        assert ("run_loops", 1) in tc.block2lines
        assert ("run_loops", 5) in tc.block2lines

        _, stderr = _compile_and_run_rust(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("loops.rs", "enter", "run_loops", "1") in matches


def test_rust_match_block_and_expr_arms():
    """Test match arms with both block bodies and bare expressions."""
    test_code = """fn match_val(x: i32) -> i32 {
    match x {
        0 => 10,
        1 => {
            let y = 20;
            y
        }
        _ => x + 100,
    }
}

fn main() {
    assert_eq!(match_val(0), 10);
    assert_eq!(match_val(1), 20);
    assert_eq!(match_val(5), 105);
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "match_test.rs")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["rust"]).instrument()
        tc = TraceCollector(test_file)
        # fn body + 3 match arms = 4 blocks
        for i in range(1, 5):
            assert ("match_val", i) in tc.block2lines

        _, stderr = _compile_and_run_rust(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("match_test.rs", "enter", "match_val", "2") in matches
        assert ("match_test.rs", "enter", "match_val", "3") in matches
        assert ("match_test.rs", "enter", "match_val", "4") in matches


def test_rust_impl_const_fn_empty_and_c2rust_style():
    """Test impl methods, const fn skipping, empty blocks, and unsafe extern C functions."""
    test_code = """const fn square(x: i32) -> i32 {
    if x > 0 {
        x * x
    } else {
        0
    }
}

const CONST_VAL: i32 = square(4);

fn empty_fn() {}

struct Counter {
    val: i32,
}

impl Counter {
    fn inc(&mut self) -> i32 {
        self.val += 1;
        self.val
    }
}

unsafe extern "C" fn c2rust_add(a: i32, b: i32) -> i32 {
    a + b
}

fn main() {
    empty_fn();
    let mut c = Counter { val: CONST_VAL };
    let v = c.inc();
    let s = unsafe { c2rust_add(v, 3) };
    assert_eq!(s, 20);
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, "advanced.rs")
        with open(test_file, "w") as f:
            f.write(test_code)

        TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=["rust"]).instrument()
        tc = TraceCollector(test_file)
        assert ("square", 1) not in tc.block2lines
        assert ("empty_fn", 1) not in tc.block2lines
        assert ("inc", 1) in tc.block2lines
        assert ("c2rust_add", 1) in tc.block2lines

        _, stderr = _compile_and_run_rust(test_file, tmpdir)
        matches = re.findall(FILE_TRACE_PATTERN, stderr)
        assert ("advanced.rs", "enter", "inc", "1") in matches
        assert ("advanced.rs", "enter", "c2rust_add", "1") in matches


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
