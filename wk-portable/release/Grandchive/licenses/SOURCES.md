# Grandchive 0.1.00 · 组件来源

[Grandchive 的源码和构建说明](https://github.com/BloodAmber/Grandchive/tree/v0.1.00)包含 Windows 启动器、界面、后端、文档解析和向量模型适配代码。上游基础版本为 [Tencent WeKnora f2a2462](https://github.com/Tencent/WeKnora/tree/f2a246292687a1c16ef0e82e011f714ca50d3679)。

各独立组件沿用其原始许可。上游的版权信息见本目录的 LICENSE、THIRD_PARTY_NOTICES.md 和 licenses 子目录，另见各组件目录下的许可文件。下列链接提供与本发行版相对应的源码。随包提供的运行库选取自上游发行文件，保留其版本标识。Grandchive 通过本地进程调用数据库、Java 和文档转换程序。

| 组件 | 版本和源码 |
| --- | --- |
| Neo4j Community（GPLv3） | [2025.10.1 源码](https://github.com/neo4j/neo4j/tree/2025.10.1) · [源码压缩包](https://github.com/neo4j/neo4j/archive/refs/tags/2025.10.1.zip) |
| Eclipse Temurin（GPLv2 + Classpath Exception） | [OpenJDK 21.0.13.1+2 源码](https://github.com/adoptium/jdk21u/tree/8799347eca78) · [构建脚本](https://github.com/adoptium/temurin-build/tree/8d9fd6fa96e5066571a13823b07c2934e5958d8b) |
| LibreOffice（MPL 2.0 等） | [26.2.7 源码](https://download.documentfoundation.org/libreoffice/src/26.2.7/) · [构建对应提交](https://git.libreoffice.org/core/+/08dfbf04dcac895fc3a8d30dbf5a00de1b9dda5e) |
| OpenSearch | [3.3.2](https://github.com/opensearch-project/OpenSearch/tree/3.3.2) · [k-NN](https://github.com/opensearch-project/k-NN) |
| CPython | [3.12.10](https://github.com/python/cpython/tree/v3.12.10) |
| Firecrawl AnyDoc（MIT） | [0.2.5 源码](https://github.com/firecrawl/anydoc/tree/v0.2.5) · [Windows x64 Python 绑定](https://pypi.org/project/firecrawl-anydoc/0.2.5/) · [许可](licenses/anydoc-MIT.txt) |
| DuckDB | [1.5.2](https://github.com/duckdb/duckdb/tree/v1.5.2) · [Excel](https://github.com/duckdb/duckdb-excel) · [Spatial](https://github.com/duckdb/duckdb-spatial) |
| llama.cpp | [b8280](https://github.com/ggml-org/llama.cpp/tree/b8280) |
| 本地向量模型 | [Qwen3-Embedding-0.6B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) · [gte-small-zh](https://huggingface.co/thenlper/gte-small-zh/tree/af7bd46fbb00b3a6963c8dd7f1786ddfbfbe973a)，后者由仓库中的 build_gte.py 量化 |

Go MySQL Driver 和 go-m1cpu 的原始源码压缩包位于 licenses/sources 子目录，SHA-256 来自上游固定版本清单。后者用于与上游通知包保持一致。Python 软件包的版本、项目地址和许可信息见 runtime/python/Lib/site-packages 中的各个 dist-info 目录。
