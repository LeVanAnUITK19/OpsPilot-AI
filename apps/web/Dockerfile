FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS build
WORKDIR /repo/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
COPY assets/brand/ /repo/assets/brand/
RUN npm run build

FROM nginx/nginx-unprivileged:1.30.9-alpine-slim@sha256:169b069632fc542f6cee7a4bc7df2c50c27364faa26df14a0fbff44ea2092607
COPY deploy/compose/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/apps/web/dist/ /usr/share/nginx/html/
USER 101:101
EXPOSE 8080
