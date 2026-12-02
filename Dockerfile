FROM python:3.12-slim

# ferramentas usadas nos exemplos (ps, less)
RUN apt-get update && apt-get install -y --no-install-recommends procps less \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . .
RUN sed -i 's/\r$//' msh && chmod +x msh

ENV TERM=xterm-256color
CMD ["python3", "msh"]
