FROM node:26.15.1-trixie-slim AS build
WORKDIR /srv
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine AS runtime
COPY --from=build /srv/dist /usr/share/nginx/html
EXPOSE 8080
