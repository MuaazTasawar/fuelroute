import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")

application = get_wsgi_application()

from apps.places import gazetteer  # noqa: E402  (needs the settings loaded above)

gazetteer.warm_up()
