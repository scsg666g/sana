# 车辆管理系统 VMS

基于《车辆管理系统开发文档 v1.0》生成的项目骨架。

## 目录结构
- `vms-server/` Spring Boot 3 + MyBatis-Plus + Spring Security + JWT 后端
- `vms-web/` Vue 3 + Vite + TS + Element Plus + Pinia 前端
- `db/` MySQL 8 建表与初始化 SQL(容器首次启动自动执行)
- `docker/` Nginx 配置等
- `docker-compose.yml` 一键编排 MySQL / Redis / 后端 / 前端

## 快速开始

### 1. 准备环境变量
```powershell
Copy-Item .env.example .env
```
按实际修改 `JWT_SECRET`、数据库密码等。

### 2. 启动依赖中间件
```bash
docker compose up -d mysql redis
```
MySQL 首次启动会自动执行 `db/01_schema.sql`、`db/02_data.sql`。

### 3. 启动后端
```bash
cd vms-server
mvn clean package -DskipTests
java -jar target/vms-server-1.0.0.jar --spring.profiles.active=dev
```
默认监听 http://localhost:8080,Swagger UI 在 `/doc.html`。

### 4. 启动前端(开发模式)
```bash
cd vms-web
npm install
npm run dev
```
默认监听 http://localhost:5173,已配置代理 `/api -> http://localhost:8080`。

### 5. 默认账号
- 用户名:`admin`
- 密码:`123456`(BCrypt 已加密入库,生产请立即修改)

## 一键全栈启动
```bash
docker compose up -d --build
```
- 前端:http://localhost
- 后端:http://localhost:8080

## 端口约定
| 服务 | 端口 |
|---|---|
| MySQL | 3306 |
| Redis | 6379 |
| 后端 | 8080 |
| 前端(dev) | 5173 |
| 前端(prod/Nginx) | 80 |

本骨架严格对齐《车辆管理系统开发文档.md》第 2/3/4/5/6/10 章。