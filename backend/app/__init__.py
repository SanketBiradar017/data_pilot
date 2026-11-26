"""DataPilot AI backend."""
import sys

# Log lines and messages contain characters such as "→", "×" and "₹". The default Windows console codec cannot encode them and logging
# would print "--- Logging error ---" tracebacks. Make the console UTF-8 and never fail on an unencodable character.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # not a text stream (captured / replaced by a test runner)
        pass
