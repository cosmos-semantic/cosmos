"""Runtime test package.

Importing the package (dotted ``python -m unittest runtime.tests.test_x`` runs
and pytest) installs the repository ``.cosmos`` pollution guard. Plain
``unittest discover -s runtime/tests`` does not import this file; there the
guard is installed by ``test_aaa_pollution_guard.py``. See
``_pollution_guard.py`` for the design.
"""
from runtime.tests import _pollution_guard as _guard

_guard.install()
