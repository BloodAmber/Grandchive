# Grandchive

Windows 本地文档知识库。把开发规范、诊断定义表和测试报告放进同一个文件树，既可以搜索 `0xF190` 这类工程编号，也可以用“如何读取车辆识别码”找相关段落。

**[下载 0.1.01 · Windows x64 便携包](https://github.com/BloodAmber/Grandchive/releases/download/v0.1.01/Grandchive-0.1.01-Windows-x64.zip)** · [发布说明与 SHA-256](https://github.com/BloodAmber/Grandchive/releases/tag/v0.1.01) · [使用说明](wk-portable/release/Grandchive/使用说明.txt) · [构建指南](BUILD.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/Grandchive-Dark.png">
  <img src="images/Grandchive-Light.png" alt="Grandchive 新对话页与侧栏">
</picture>

## 开始使用

1. 从 Releases 下载 Windows x64 便携包。GitHub 自动生成的 Source code 压缩包用于开发。
2. 把整个文件夹解压到可写的短路径，双击 `Grandchive.exe`。启动完成后浏览器会打开 [本机知识库](http://127.0.0.1:18780/)。
3. 新建文档知识库，选择向量模型并导入文档。完成索引后即可检索。问答、Wiki 生成和实体关系抽取需要另配对话模型。
4. 关闭网页后服务仍在运行。右击系统托盘里的白底黑色 **A**，选择“安全退出”。等图标消失后再备份或搬移文件夹。

## 文件和检索

- **目录同步**　默认目录在 `data/workspace`。可在文件树里展开文件夹、拖动、重命名和按目录导入。文件树删除已同步的文件或文件夹时，默认移入 Windows 回收站。外部同步目录需要单独备份。
- **文档解析**　支持常见 Office 文件、PDF、扫描页和表格。0.1.01 新增 DOCM、XLSM、PPTM、ODT、ODS、ODP、RTF、XLSB 和 XLTX，导入时不会执行 VBA 宏。包内包含文档解析、旧格式转换和 OCR 组件。涉及编号和表格数值时请核对原件。
- **本地检索**　OpenSearch 提供关键词和向量检索。默认 Qwen3-Embedding-0.6B 使用 Vulkan 加速，显卡不可用时回退到 CPU。低配置设备可选 CPU 版 gte-small-zh。不同向量模型的索引不能混用。
- **模型与图谱**　可通过 OpenAI 兼容接口单选或多选添加对话模型。包内提供 Neo4j，实体抽取还需要在知识库里启用对应功能。模型能否识别图片、执行工具调用取决于具体服务。

## 运行与数据

适用于 Windows 10 / 11 x64。无需另装 Docker、Office、Java、Python 或数据库。程序未经代码签名。内置的是向量模型；对话模型需要自行配置。选择云端模型后，相关提问、文档片段或图片可能会发送给该服务商。

这是免登录的个人版，只应在可信电脑上使用。请勿将本地服务端口转发到公网或局域网。复制已使用的目录时请保留 `data` 和密钥，切勿将该目录作为空白安装包公开分享。升级前请先安全退出并备份。

## 源码与许可

Grandchive 基于 [Tencent WeKnora](https://github.com/Tencent/WeKnora/tree/f2a246292687a1c16ef0e82e011f714ca50d3679) 的开源代码独立改造。上游版本号、数据库和接口中的兼容标识继续保留。

- [wk-review](wk-review/) 包含前端、Go 服务、数据库迁移、上游文档和本地适配。
- [wk-portable](wk-portable/) 包含启动器、托盘、图标源码、便携运行配置、解析器、向量服务和测试。
- [上游许可](LICENSE) · [第三方声明](wk-review/THIRD_PARTY_NOTICES.md) · [运行组件与对应源码](wk-portable/release/Grandchive/licenses/SOURCES.md)

各第三方组件、模型及素材按各自许可使用。
