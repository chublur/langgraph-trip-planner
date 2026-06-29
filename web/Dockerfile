# 智能旅行规划助手 - Web 界面（多阶段：Node 构建 + Nginx 托管）
# 构建:
#   docker build -t trip-planner-web ./web \
#     --build-arg VITE_BAIDU_MAP_AK=your_ak
# 运行: docker run -p 80:80 trip-planner-web

FROM node:20-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci

COPY . .

# 空字符串表示同源，由 Nginx 将 /api 反代到后端
ARG VITE_API_BASE_URL=
ARG VITE_BAIDU_MAP_AK=
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_BAIDU_MAP_AK=${VITE_BAIDU_MAP_AK}

RUN npm run build

FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1

CMD ["nginx", "-g", "daemon off;"]
