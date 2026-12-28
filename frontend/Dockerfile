FROM node:26.15.1-trixie-slim AS deps
WORKDIR /srv
COPY package.json package-lock.json ./
RUN npm ci
COPY . .

FROM deps AS test
RUN chown -R node:node /srv
USER node
CMD ["npm", "test"]

FROM deps AS build
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.31.7-alpine-slim AS runtime
# Apply Alpine security fixes released after the base image was built.
USER root
RUN apk upgrade --no-cache
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /srv/dist /usr/share/nginx/html
EXPOSE 8080
