"""The log of the backend goes nowhere while the tests run; a test that looks at it sets up its own."""
import io

from backend.Log import Log

Log.setup("", io.StringIO())
