"""
Tests for Python tree-sitter based instrumentation.
"""
import tempfile
import os
from app.instrumenters.tree_sitter_bb import TreeSitterInstrumenter, LANGUAGES


def test_python_language_config():
    """Test that Python language configuration is correctly loaded."""
    assert "python" in LANGUAGES
    config = LANGUAGES["python"]
    assert config["extensions"] == [".py"]
    assert config["header"] == "import sys"
    assert "sys.stderr.write" in config["print_statement"]


def test_simple_function_instrumentation():
    """Test basic function instrumentation."""
    test_code = '''
def hello():
    print("world")
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        results = instrumenter.instrument()
        
        assert len(results) == 1
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Verify trace statements are added
        assert 'sys.stderr.write("[test.py] enter hello 1' in instrumented
        assert 'import sys' in instrumented


def test_if_elif_else_instrumentation():
    """Test if/elif/else block instrumentation."""
    test_code = '''
def check(x):
    if x > 0:
        return "positive"
    elif x < 0:
        return "negative"
    else:
        return "zero"
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Verify all branches are instrumented (function body + 3 branches)
        assert instrumented.count('sys.stderr.write') == 8  # 4 enter + 4 exit (commented)


def test_loops_instrumentation():
    """Test for and while loop instrumentation."""
    test_code = '''
def loops():
    for i in range(10):
        print(i)
    
    while True:
        break
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Function body + for body + while body = 3 blocks
        assert 'enter loops 1' in instrumented  # function body
        assert 'enter loops 2' in instrumented  # for body
        assert 'enter loops 3' in instrumented  # while body


def test_try_except_finally_instrumentation():
    """Test exception handling instrumentation."""
    test_code = '''
def handle():
    try:
        risky()
    except ValueError:
        handle_value()
    except Exception:
        handle_other()
    finally:
        cleanup()
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Function + try + 2 excepts + finally = 5 blocks
        assert 'enter handle 1' in instrumented
        assert 'enter handle 2' in instrumented  # try
        assert 'enter handle 3' in instrumented  # except ValueError
        assert 'enter handle 4' in instrumented  # except Exception
        assert 'enter handle 5' in instrumented  # finally


def test_async_function_instrumentation():
    """Test async function instrumentation."""
    test_code = '''
async def async_func():
    await something()
    return 42
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Async functions should be instrumented like sync functions
        assert 'enter async_func 1' in instrumented


def test_class_methods_instrumentation():
    """Test class method instrumentation."""
    test_code = '''
class MyClass:
    def method(self):
        return self.value
    
    @staticmethod
    def static_method():
        return 42
    
    @classmethod
    def class_method(cls):
        return cls.name
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # All methods should be instrumented
        assert 'enter method 1' in instrumented
        assert 'enter static_method 1' in instrumented
        assert 'enter class_method 1' in instrumented


def test_with_statement_instrumentation():
    """Test with statement instrumentation."""
    test_code = '''
def read_file():
    with open("file.txt") as f:
        content = f.read()
    return content
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Function body + with body = 2 blocks
        assert 'enter read_file 1' in instrumented
        assert 'enter read_file 2' in instrumented


def test_decorated_function_instrumentation():
    """Test decorated function instrumentation."""
    test_code = '''
def decorator(f):
    return f

@decorator
def decorated():
    return "hello"
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Both functions should be instrumented
        assert 'enter decorator 1' in instrumented
        assert 'enter decorated 1' in instrumented


def test_nested_functions_instrumentation():
    """Test nested function instrumentation."""
    test_code = '''
def outer():
    def inner():
        return "inner"
    return inner()
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # Both functions should be instrumented
        assert 'enter outer 1' in instrumented
        assert 'enter inner 1' in instrumented


def test_header_insertion_with_existing_imports():
    """Test that import sys is added after existing imports."""
    test_code = '''import os
import re

def func():
    pass
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # import sys should come after import re
        lines = instrumented.split('\n')
        os_idx = next(i for i, l in enumerate(lines) if 'import os' in l)
        re_idx = next(i for i, l in enumerate(lines) if 'import re' in l)
        sys_idx = next(i for i, l in enumerate(lines) if 'import sys' in l)
        
        assert os_idx < re_idx < sys_idx


def test_header_insertion_without_imports():
    """Test that import sys is added at the beginning when no imports exist."""
    test_code = '''
def func():
    pass
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # import sys should be at the beginning
        assert instrumented.startswith('import sys')


def test_indentation_preservation():
    """Test that indentation is correctly preserved."""
    test_code = '''
def func():
    if True:
        for i in range(10):
            if i % 2 == 0:
                print(i)
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax - this will fail if indentation is wrong
        compile(instrumented, 'test.py', 'exec')
        
        # Check that deeply nested blocks have proper indentation
        lines = instrumented.split('\n')
        for line in lines:
            if 'enter func 5' in line:  # deeply nested if block
                # Should have 16 spaces of indentation
                assert line.startswith(' ' * 16)


def test_function_local_imports():
    """Test that import sys is placed at module level, not inside functions with local imports."""
    test_code = '''from os import path

def setup():
    from sys import argv
    from json import loads
    return loads(argv[1])
'''
    
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = os.path.join(tmpdir, 'test.py')
        with open(test_file, 'w') as f:
            f.write(test_code)
        
        instrumenter = TreeSitterInstrumenter(tmpdir, tmpdir, instr_languages=['python'])
        instrumenter.instrument()
        
        with open(test_file, 'r') as f:
            instrumented = f.read()
        
        # Verify syntax
        compile(instrumented, 'test.py', 'exec')
        
        # import sys should be at module level (line 2), not inside the function
        lines = instrumented.split('\n')
        assert 'import sys' in lines[1], "import sys should be at line 2 (after module-level import)"
        
        # Verify function-local imports are not affected
        assert 'from sys import argv' in instrumented
        assert 'from json import loads' in instrumented



if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
