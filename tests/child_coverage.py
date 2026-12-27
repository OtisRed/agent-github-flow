"""Optionally run a test's child Python CLI under coverage (CI/Sonar only)."""
import os
import sys

# Bootstrap for isolated (-I) children: PYTHONPATH is ignored, so the coverage
# location is passed explicitly. COVERAGE_RCFILE/COVERAGE_FILE still apply.
_ISOLATED = ('import sys; sys.path.insert(0, sys.argv.pop(1)); '
             'from coverage.cmdline import main; sys.argv[0] = "coverage"; sys.exit(main())')


def python_command(script, *flags):
    """Build the child CLI command with an explicit coverage context when measuring."""
    if os.environ.get('AGF_MEASURE_CHILDREN') != '1':
        return [sys.executable, *flags, str(script)]
    run = ['run', '--parallel-mode', f'--context=cli:{script.name}', str(script)]
    if '-I' in flags:
        import coverage
        location = os.path.dirname(os.path.dirname(coverage.__file__))
        return [sys.executable, *flags, '-c', _ISOLATED, location, *run]
    return [sys.executable, *flags, '-m', 'coverage', *run]
