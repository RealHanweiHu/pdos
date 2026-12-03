# PDOS Next frontend image for Next.js 16 production server (D210).
FROM node:22-slim AS builder

ARG NPM_CONFIG_REGISTRY=https://registry.npmjs.org

ENV PNPM_HOME="/pnpm"
ENV PATH="$PNPM_HOME:$PATH"
ENV NPM_CONFIG_REGISTRY="$NPM_CONFIG_REGISTRY"
ENV COREPACK_NPM_REGISTRY="$NPM_CONFIG_REGISTRY"
ENV NODE_OPTIONS="--max-old-space-size=2048"
RUN corepack enable && corepack prepare pnpm@11.16.0 --activate

WORKDIR /app/web
COPY web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile --registry="$NPM_CONFIG_REGISTRY"

COPY web ./
RUN mkdir -p /app/web/public && pnpm build

FROM node:22-slim AS runner
ARG NPM_CONFIG_REGISTRY=https://registry.npmjs.org
ENV NODE_ENV=production \
    TZ=Asia/Shanghai \
    PNPM_HOME="/pnpm" \
    PATH="$PNPM_HOME:$PATH" \
    COREPACK_NPM_REGISTRY="$NPM_CONFIG_REGISTRY"
RUN corepack enable && corepack prepare pnpm@11.16.0 --activate

WORKDIR /app/web
COPY --from=builder /app/web/package.json /app/web/pnpm-lock.yaml ./
COPY --from=builder /app/web/node_modules ./node_modules
COPY --from=builder /app/web/.next ./.next
COPY --from=builder /app/web/public ./public

RUN useradd --system --uid 10002 --create-home pdosweb && \
    chown -R pdosweb:pdosweb /app/web

USER pdosweb
EXPOSE 3000
CMD ["./node_modules/.bin/next", "start", "--hostname", "0.0.0.0", "--port", "3000"]
