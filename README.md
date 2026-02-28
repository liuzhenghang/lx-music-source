# lx-music-source

一个专为 lx-music 客户端设计的音源代理与缓存服务，通过智能缓存策略解决家庭多用户场景下的频率限制问题，简化音源更新流程。

## 📋 项目简介

目前很多音源服务对请求频率进行了限制，在家庭多用户共享场景下容易触发限制，且音源更新流程复杂。本项目提供了一个中转代理加本地缓存策略，部署在家庭网络中，为所有客户端提供统一的音源访问入口，有效避免频率限制问题。

## ✨ 核心特性

- **智能缓存机制**：基于 `source`、`songId`、`quality` 三元组进行精确匹配缓存
- **本地文件存储**：自动下载并缓存音乐文件和封面图片，减少重复请求
- **透明代理**：完全兼容上游 API，无需修改客户端配置
- **高性能查询**：使用 SQLite 数据库和联合索引优化查询性能
- **分布式 ID**：采用雪花算法生成唯一标识符
- **日志记录**：完整的请求日志记录，按日期自动分割
- **Docker 部署**：开箱即用的容器化部署方案

## 🏗️ 技术架构

- **Web 框架**：FastAPI
- **异步 HTTP 客户端**：httpx
- **数据库**：SQLite
- **ID 生成**：雪花算法（Snowflake）
- **容器化**：Docker + Docker Compose
- **Python 版本**：3.13

## 🚀 快速开始

### 环境要求

- Docker & Docker Compose
- Python 3.13（本地开发）

### Docker 部署（推荐）

1. **克隆项目**
```bash
git clone <repository-url>
cd lx-music-source
```

2. **配置环境变量**

创建 `.env` 文件：
```env
API_URL=https://source.shiqianjiang.cn/api/music
API_KEY=your_api_key_here
FILE_BASE_URL=http://your-server-ip:8000
HOST=0.0.0.0
PORT=8000
MACHINE_ID=1
```

3. **启动服务**
```bash
docker-compose up -d
```

4. **查看日志**
```bash
docker-compose logs -f
```

### 本地开发

1. **安装依赖**
```bash
pip install -r requirements.txt
```

2. **设置环境变量**
```bash
export API_URL=https://source.shiqianjiang.cn/api/music
export API_KEY=your_api_key_here
export FILE_BASE_URL=http://localhost:8000
```

3. **运行服务**
```bash
python main.py
```

## ⚙️ 配置说明

### 环境变量

| 变量名 | 必填 | 默认值 | 说明 |
|--------|------|--------|------|
| `API_URL` | ✅ | - | 上游音源 API 地址 |
| `API_KEY` | ❌ | - | API 密钥（如需要） |
| `FILE_BASE_URL` | ❌ | - | 本地文件访问基础 URL |
| `DATA_DIR` | ❌ | `data` | 数据存储目录 |
| `HOST` | ❌ | `0.0.0.0` | 服务监听地址 |
| `PORT` | ❌ | `8000` | 服务监听端口 |
| `MACHINE_ID` | ❌ | `1` | 雪花算法机器 ID |

### 目录结构

```
lx-music-source/
├── main.py                 # 主程序文件
├── requirements.txt        # Python 依赖
├── Dockerfile              # Docker 镜像构建文件
├── docker-compose.yml      # Docker Compose 配置
├── data/                   # 数据目录（自动创建）
│   ├── img/               # 封面图片缓存
│   ├── file/              # 音乐文件缓存
│   └── music_cache.db     # SQLite 数据库
└── logs/                   # 日志目录（自动创建）
    └── YYYY-MM-DD.log     # 按日期分割的日志文件
```

## 📡 API 接口

### 代理接口

- **路径**：`/url`
- **方法**：`GET`
- **说明**：代理上游音源 API，自动处理缓存逻辑

**请求参数**：
- `source`: 音源标识（如 `tx`、`wy`、`kg` 等）
- `songId`: 歌曲 ID
- `quality`: 音质（如 `flac`、`320k` 等）
- `musicInfo`: URL 编码的 JSON 字符串（包含歌曲元信息）

**响应示例**：
```json
{
  "code": 200,
  "url": "http://your-server:8000/file/xxx.flac",
  "name": "歌曲名称",
  "singer": "歌手名称",
  "interval": "04:42",
  "albumName": "专辑名称",
  "img": "http://your-server:8000/img/xxx.jpg",
  "message": "成功(本地缓存)",
  "type": 1,
  "source": "tx",
  "songId": "004LpxQG1sf7FK",
  "quality": "flac"
}
```

### 文件服务接口

- **封面图片**：`GET /data/img/{filename}`
- **音乐文件**：`GET /data/file/{filename}`

## 🔄 工作流程

1. **请求到达**：客户端请求 `/url` 接口
2. **缓存查询**：根据 `source`、`songId`、`quality` 查询本地缓存
3. **缓存命中**：如果存在缓存，直接返回本地文件 URL
4. **上游请求**：缓存未命中时，代理请求上游 API
5. **文件下载**：请求成功后，异步下载音乐文件和封面图片
6. **数据入库**：将元信息和文件路径保存到数据库
7. **响应返回**：返回处理后的响应给客户端

## 📊 数据库 schema

```sql
CREATE TABLE music_cache (
    id TEXT PRIMARY KEY,              -- 雪花算法生成的 ID
    source TEXT NOT NULL,             -- 音源标识
    songId TEXT NOT NULL,             -- 歌曲 ID
    quality TEXT NOT NULL,            -- 音质
    name TEXT,                        -- 歌曲名称
    singer TEXT,                      -- 歌手
    interval TEXT,                    -- 时长
    albumName TEXT,                   -- 专辑名称
    img TEXT,                         -- 封面图片 URL
    img_filename TEXT,                -- 封面图片文件名
    url TEXT,                         -- 原始音乐 URL
    file_name TEXT,                   -- 音乐文件名
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_music_cache_composite ON music_cache(source, songId, quality);
```

## 📝 日志说明

所有日志文件存储在 `logs/` 目录下，按日期自动分割：

- **格式**：`YYYY-MM-DD.log`
- **内容**：包含 `[IN]`、`[OUT]`、`[CACHE HIT]`、`[CACHE SAVE FAILED]` 等操作日志
- **时间戳**：每条日志包含完整的时间戳信息

## 🔧 客户端配置

在 lx-music 客户端中，将音源 API 地址配置为本服务的地址：

```
http://your-server-ip:8000/url
```

## ⚠️ 注意事项

1. **存储空间**：音乐文件和图片会占用磁盘空间，建议定期清理或设置存储限制
2. **网络带宽**：首次请求需要下载文件，确保网络带宽充足
3. **API 密钥**：如上游 API 需要密钥，务必正确配置 `API_KEY` 环境变量
4. **文件权限**：确保 Docker 容器有读写 `data/` 和 `logs/` 目录的权限
5. **并发性能**：SQLite 在高并发场景下可能存在性能瓶颈，生产环境建议使用 PostgreSQL 或 MySQL

## 📄 许可证

[根据实际情况填写]

## 🤝 贡献

欢迎提交 Issue 和 Pull Request。

## 📮 联系方式

[根据实际情况填写]
