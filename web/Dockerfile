FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
# 使用 lockfile 做确定性安装；npm 源偶发 TLS 断连时重试一次
RUN npm ci --no-audit --no-fund || (sleep 3 && npm ci --no-audit --no-fund)

FROM node:22-alpine AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
ARG NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8100
ENV NEXT_PUBLIC_API_BASE_URL=${NEXT_PUBLIC_API_BASE_URL}
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=builder /app/package.json ./package.json
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/.next ./.next
RUN chown -R node:node /app
USER node
EXPOSE 3000
CMD ["npm", "run", "start"]
