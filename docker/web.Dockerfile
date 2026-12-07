# Image of the web client (ADR-0013): the static build of web/, served by Caddy together with
# the API on one origin. Build from the repository root: docker build -f docker/web.Dockerfile .

FROM node:22.17.0-alpine AS build
WORKDIR /web
# Dependencies first, so code changes do not invalidate this layer.
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM caddy:2.11.9-alpine
COPY docker/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /web/dist /srv
