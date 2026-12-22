# RMan Comics

漫画浏览与阅读服务，提供多来源作品浏览、收藏、作品关系信息、即时翻译和上色队列等功能。前端文件位于 `static/`，Flask 服务入口为 `app.py`。

## 网站使用

1. 打开部署者配置的 HTTPS 网站地址并登录账号。
2. 从首页或搜索入口查找漫画，打开作品详情后选择章节开始阅读。
3. 阅读页可使用即时翻译。收藏页可提交上色任务，任务由后台渲染进程处理。
4. 登录管理员账号后，可从管理入口查看用户活动和服务用量。

可用来源和功能会受服务器配置、第三方站点状态及已配置的服务密钥影响。

## Docker 部署

需要 Docker、Docker Compose、一个可连接的 PostgreSQL 数据库，以及部署用的 HTTPS 反向代理。当前 `compose.yaml` 使用外部 Docker 网络 `pairdrop-proxy`，并将 Web 容器和渲染进程连接到该网络。

1. 准备环境文件和持久化目录。

   ```bash
   mkdir -p data
   touch app.env
   chmod 600 app.env
   ```

2. 在 `app.env` 中设置基础变量。密钥请为自己的部署生成，勿提交到 Git。

   ```dotenv
   SESSION_KEY=替换为随机会话密钥
   LIBRARY_KEY=替换为64位十六进制密钥
   PASSWORD_HASH=替换为Werkzeug生成的密码哈希
   DATABASE_URL=postgresql://用户:密码@数据库主机:5432/数据库名
   ```

   可用 `openssl rand -hex 32` 生成 `SESSION_KEY` 和 `LIBRARY_KEY`。`PASSWORD_HASH` 可在安装了 Werkzeug 的 Python 环境中用 `werkzeug.security.generate_password_hash()` 生成。数据库需要允许容器连接，具体数据库初始化以当前部署使用的 schema 为准。

3. 确认外部网络存在。若部署环境使用不同网络名，请同步调整 `compose.yaml` 中的网络配置。

   ```bash
   docker network inspect pairdrop-proxy >/dev/null 2>&1 || docker network create pairdrop-proxy
   ```

4. 构建并启动 Web 服务和渲染进程。

   ```bash
   docker compose up -d --build
   docker compose ps
   docker compose logs -f pixiv-library render-worker
   ```

5. 将 HTTPS 反向代理接入 `pairdrop-proxy` 网络，并将站点流量转发到 `pixiv-library:8080`。完成后通过公网 HTTPS 地址检查登录和阅读功能。

`./data` 保存运行数据库、缓存和服务数据，升级镜像前应备份该目录。AI、外部漫画来源及上色服务的额外环境变量可按 `app.env` 中的部署配置添加。不要把 `app.env`、数据库文件或用户数据提交到仓库。

## 许可证

本仓库原创代码采用 MIT License，见 `LICENSE`。`static/fonts/` 中字体资源受其目录内的 `LICENSE.txt` 约束。
