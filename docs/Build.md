# Windows 桌面端构建说明

## 环境要求

- Windows x64
- Node.js 20+ 与 npm
- Python 3.13 x64（用于准备内置嵌入式运行库）

## 构建步骤

1. 在仓库根目录安装 Electron 构建依赖：
   ```bash
   npm install
   ```
2. 生成内置到安装包中的精简 Python 3.13 本地分析运行库（输出至 `build/embed-python`）：
   ```bash
   python tools/build_embed_python.py
   ```
3. 打包 Windows 安装包（NSIS）与绿色免安装压缩包（ZIP）：
   ```bash
   npm run build:win
   ```

　　构建产物输出在 `dist/0.2.1-rc.1/` 下，包括 `PitchBloom-Setup-0.2.1-rc.1.exe` 与 `PitchBloom-0.2.1-rc.1-win.zip`。

## 轻量测试

- 运行前端与音高视图单元测试：`node --test tests/motion.test.js tests/music.test.js tests/pitch.test.js`
- 运行 Python 单元测试：`python -m unittest discover -s tests -p "test_model_store.py"` 与 `test_soramimi.py`
- 运行 Electron 冒烟检查：`npx electron . --check`
