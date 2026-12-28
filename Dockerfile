FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
COPY migrations ./migrations
ENV HOLDFIRE_MIGRATIONS=/app/migrations
RUN useradd --uid 10001 holdfire && mkdir /state && chown holdfire /state
USER holdfire
ENTRYPOINT ["holdfire"]
