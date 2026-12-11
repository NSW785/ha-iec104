"""Home Assistant independent IEC 60870-5-104 protocol stack.

This package must not import ``homeassistant`` or anything from its parent
package, so it can be tested and later published on its own. The test
``tests/protocol/test_isolation.py`` enforces this.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.2.0"
