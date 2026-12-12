FROM python:3.9-alpine AS builder
WORKDIR /opt/kobodl/src

ENV PATH="/opt/kobodl/local/venv/bin:$PATH"
ENV VIRTUAL_ENV="/opt/kobodl/local/venv"

RUN apk add --no-cache gcc libc-dev libffi-dev
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY . .

RUN uv venv /opt/kobodl/local/venv && uv pip install --no-cache .

# Distributable Stage
FROM python:3.9-alpine
WORKDIR /opt/kobodl/src

ENV PATH="/opt/kobodl/local/venv/bin:$PATH"

RUN apk add --no-cache tini

COPY --from=builder /opt/kobodl /opt/kobodl

ENTRYPOINT ["/sbin/tini", "--", "kobodl"]
