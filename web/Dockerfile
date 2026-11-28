# Build do front (Vite) servido pelo nginx, que também repassa /api para a hub-api.
# Front e API no mesmo endereço: sem CORS, e o cookie SameSite=Strict continua valendo.
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
