"""
Django settings for FuelRoute project.
"""

import os
from pathlib import Path
from urllib.parse import unquote, urlparse
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.getenv(
    'SECRET_KEY',
    'django-insecure-fuelroute-local-dev-key-change-in-production',
)

DEBUG = os.getenv('DEBUG', 'True').strip().lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')
    if host.strip()
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'rest_framework',
    'routing',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'routing' / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database configuration: PostgreSQL via DATABASE_URL with SSL required (no SQLite fallback)
DATABASE_URL = os.getenv('DATABASE_URL', '').strip()
if not DATABASE_URL:
    raise ImproperlyConfigured(
        'DATABASE_URL environment variable is required and must point to PostgreSQL.'
    )

_parsed_db = urlparse(DATABASE_URL)
if _parsed_db.scheme not in ('postgres', 'postgresql'):
    raise ImproperlyConfigured(
        f"Unsupported DATABASE_URL scheme '{_parsed_db.scheme}'. PostgreSQL is required."
    )

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': _parsed_db.path.lstrip('/') or 'postgres',
        'USER': unquote(_parsed_db.username or ''),
        'PASSWORD': unquote(_parsed_db.password or ''),
        'HOST': _parsed_db.hostname or 'localhost',
        'PORT': str(_parsed_db.port or 5432),
        'CONN_MAX_AGE': int(os.getenv('DB_CONN_MAX_AGE', '0')),
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': {
            'sslmode': os.getenv('DB_SSLMODE', 'require'),
        },
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# CORS
CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        'CORS_ALLOWED_ORIGINS',
        'http://localhost:8000,http://127.0.0.1:8000',
    ).split(',')
    if origin.strip()
]

# Caching
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'fuelroute-cache',
        'OPTIONS': {
            'MAX_ENTRIES': 5000,
        },
    }
}

# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_PARSER_CLASSES': [
        'rest_framework.parsers.JSONParser',
    ],
    'UNAUTHENTICATED_USER': None,
}

# Production security hardening
if not DEBUG:
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    X_FRAME_OPTIONS = 'DENY'

# Logging
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'standard': {
            'format': '%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'standard',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': os.getenv('LOG_LEVEL', 'INFO'),
    },
    'loggers': {
        'routing': {
            'handlers': ['console'],
            'level': os.getenv('LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
    },
}

# FuelRoute Vehicle & Optimization Constants (fixed per assessment spec)
VEHICLE_MAX_RANGE_MILES = 500.0
VEHICLE_MPG = 10.0
VEHICLE_TANK_CAPACITY_GALLONS = 50.0
VEHICLE_INITIAL_FUEL_GALLONS = 50.0

DEFAULT_CORRIDOR_MILES = float(os.getenv('DEFAULT_CORRIDOR_MILES', '10'))
MAX_CORRIDOR_MILES = float(os.getenv('MAX_CORRIDOR_MILES', '50'))

# External API Configuration
NOMINATIM_BASE_URL = os.getenv(
    'NOMINATIM_BASE_URL',
    'https://nominatim.openstreetmap.org/search',
)
NOMINATIM_USER_AGENT = os.getenv(
    'NOMINATIM_USER_AGENT',
    'FuelRoute/1.0 (Spotter.ai Backend Assessment)',
)
NOMINATIM_TIMEOUT_SECONDS = float(os.getenv('NOMINATIM_TIMEOUT_SECONDS', '10'))
NOMINATIM_MIN_INTERVAL_SECONDS = float(os.getenv('NOMINATIM_MIN_INTERVAL_SECONDS', '1.1'))

OSRM_BASE_URL = os.getenv(
    'OSRM_BASE_URL',
    'https://router.project-osrm.org/route/v1/driving/',
)
OSRM_TIMEOUT_SECONDS = float(os.getenv('OSRM_TIMEOUT_SECONDS', '15'))

CENSUS_GEOCODER_URL = os.getenv(
    'CENSUS_GEOCODER_URL',
    'https://geocoding.geo.census.gov/geocoder/locations/addressbatch',
)
CENSUS_TIMEOUT_SECONDS = float(os.getenv('CENSUS_TIMEOUT_SECONDS', '30'))

GEOCODE_CACHE_TTL = int(os.getenv('GEOCODE_CACHE_TTL', '86400'))
ROUTE_CACHE_TTL = int(os.getenv('ROUTE_CACHE_TTL', '3600'))
