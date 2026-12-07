import os
import sys
from pathlib import Path

# Make "config" and "store" importable when the app is started from the repository root (Vercel).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
app = application  # Vercel's Python runtime looks for "app"
