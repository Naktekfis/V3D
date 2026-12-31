# Bullseye uses glibc 2.31, whose pthread_create does not need clone3.
FROM python:3.10.18-slim-bullseye
WORKDIR /app
COPY server.py /app/server.py
COPY viewer.html /app/viewer.html
USER 1000:1000
EXPOSE 8443
ENTRYPOINT ["python3", "-B", "/app/server.py", "--data", "/data"]
