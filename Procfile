web: flask db upgrade && gunicorn -w 1 -k gthread --threads 4 --bind 0.0.0.0:$PORT --timeout 60 app:app
