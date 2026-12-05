# Google Colab CUDA 有聲書生成指南

本指南說明如何使用 Google Colab GPU (CUDA) 執行 IndexTTS-2.5 有聲書章節生成，消除本機 Apple Silicon (MPS) 在長時生成時的記憶體與 swap 負擔，並透過 Google Drive 進行斷點續傳與自動歸檔。

Colab 的系統 Python 版本比 IndexTTS 支援的版本新。Notebook 會先安裝 `uv`，再用 `uv venv --python 3.11` 建立 `/content/.venv`，所有套件安裝與生成指令都在這個 Python 3.11 環境執行。設定只有一份：儲存庫內的 `config/colab-cuda.toml`。Notebook 只讀取這個檔案，不會在 Google Drive 另外建立或改寫設定。

## 一、本機素材位置清單 (Local File Inventory)

開始使用 Colab 前，先確認本機既有的有聲書專案資產：

### 1. 聲音參考音檔 (Speaker Reference Voice)

- **選定發音人**：圓圓 (Yuanyuan)
- **主要路徑**：`/Users/howard/index-tts-workspace/index-tts/prompts/voice.wav`
- **備份路徑**：`/Users/howard/index-tts-workspace/index-tts/prompts/yuanyuan/yuanyuan_vocals_30s.wav`
- **音訊格式**：Mono PCM 16-bit, 22,050 Hz（約 30 秒人聲純音軌）
- **SHA-256 驗證碼**：`d8ba82bf2f84c2c0ff0ea03d8f9f2fcfef2ac0592a384381a4415fd8f53d71b7`

### 2. 章節腳本文稿

- **目錄路徑**：`/Users/howard/Downloads/幽靈的禮物/volume-price-analysis-en-chapters/zh-simplified-tts/scripts/`
- **章節清單**：
  - `00-foreword-zh-simplified.md`
  - `01-chapter-one-zh-simplified.md`
  - `02-chapter-two-zh-simplified.md`
  - `03-chapter-three-zh-simplified.md`
  - `04-chapter-four-zh-simplified.md`
  - `05-chapter-five-zh-simplified.md`
  - `06-chapter-six-zh-simplified.md`
  - `07-chapter-seven-zh-simplified.md`
  - `08-chapter-eight-zh-simplified.md`
  - `09-chapter-nine-zh-simplified.md`
  - `10-chapter-ten-zh-simplified.md`
  - `11-chapter-eleven-zh-simplified.md`
  - `12-chapter-twelve-zh-simplified.md`

### 3. 本地成品與發布腳本

- **本地音訊存放目錄**：`/Users/howard/Downloads/幽靈的禮物/volume-price-analysis-en-chapters/zh-simplified-tts/audio/`
- **Cloudflare R2 / Podcast 發布腳本**：`/Users/howard/Downloads/幽靈的禮物/volume-price-analysis-en-chapters/zh-simplified-tts/publish_podcast.py`
- **R2 Bucket**：`howard-audiobooks`
- **公開 Feed URL**：`https://pub-43dc4106670549999990fa09d26d8316.r2.dev/feed.xml`

## 二、執行架構與 Google Drive 目錄

Notebook 在 Colab 執行時會建立以下位置：

- **Python 3.11 環境**：`/content/.venv`，由 `uv venv --python 3.11` 建立。
- **上游 IndexTTS**：`/content/index-tts`，用來提供 `--project-root`。
- **管線儲存庫**：`/content/index-tts-audiobook`，包含 notebook 讀取的 `config/colab-cuda.toml`。
- **工作區**：Google Drive 的 `MyDrive/audiobook-workspace/`。

```text
Google Drive: 我的雲端硬碟/
└── audiobook-workspace/
    ├── checkpoints/
    │   └── IndexTTS-2.5/        # 模型權重 (初次執行時自動由 Hugging Face 下載，約 4.3 GB)
    ├── prompts/
    │   └── voice.wav            # 請將本機 voice.wav 上傳至此
    ├── scripts/
    │   ├── 00-foreword.md       # 請將章節 Markdown 文稿上傳至此
    │   ├── 01-chapter-one.md
    │   └── ...
    └── output/                  # 生成結果（包含章節完整 WAV、manifest 與每段 chunk）
        ├── 00-foreword.wav
        ├── 00-foreword.manifest.json
        └── 00-foreword.chunks/
```

設定檔不在 Google Drive 工作區內，避免出現第二份會與儲存庫版本漂移的設定。若需要調整 `device`、`max_seconds_per_char`、情緒向量等參數，請修改儲存庫的 `config/colab-cuda.toml`。在同一次 Colab 工作階段內，直接編輯 `/content/index-tts-audiobook/config/colab-cuda.toml` 後重跑生成即可；若要跨工作階段保留，請在自己的 fork 修改後讓 Notebook 重新 clone。

## 三、Colab 操作步驟

### 步驟 1：開啟 Notebook

1. 瀏覽器前往 [Google Colab](https://colab.research.google.com/)。
2. 選擇 **GitHub** 分頁，輸入專案網址或組織名稱：`HOWARD1021/index-tts-audiobook`。
3. 點選開啟 **`notebooks/colab_indextts_render.ipynb`**。

### 步驟 2：切換至 GPU 執行階段

1. 點擊頂部選單 **執行階段 (Runtime) ➔ 變更執行階段類型 (Change runtime type)**。
2. 硬體加速器選擇 **T4 GPU**（Colab 免費版即可）或 **L4 / A100**（Colab Pro）。
3. 儲存設定。

### 步驟 3：依序執行 Notebook 單元格

1. **建立 Python 3.11 環境**：安裝 `uv`、clone `index-tts` 與 `index-tts-audiobook`，執行 `uv venv --python 3.11`，再把 IndexTTS、官方依賴與 `index-tts-audiobook[indextts]` 安裝到 `/content/.venv`。若遇到 `No module named 'fugashi'`，重新執行此單元格後再生成。
2. **檢查 GPU**：用虛擬環境的 Python 確認 PyTorch 看得到 CUDA 裝置。
3. **掛載 Google Drive**：授權掛載並建立 `checkpoints/`、`prompts/`、`scripts/`、`output/`。
4. **下載模型**：若 Drive 中已有權重就跳過；否則從 Hugging Face 下載 `IndexTeam/IndexTTS-2.5` 到 Drive。
5. **讀取設定**：載入 `config/colab-cuda.toml`，並顯示裝置與情緒向量長度。這一步只讀取，不會寫入設定。
6. **準備文稿與參考音訊**：確認 `prompts/` 內有 WAV，`scripts/` 內有章節稿；沒有範例稿時會建立 `sample-chapter.md`。
7. **準備與切分**：執行 `audiobook prepare` 與 `audiobook plan`。
8. **生成單章**：執行 `audiobook render` 產生 `sample-chapter.wav`。
9. **驗證與試聽**：執行 `audiobook validate`，通過後可直接在 Notebook 內播放。
10. **批次生成**：執行最後一個單元格，循序處理 `scripts/` 底下所有 `.md` 與 `.txt` 章節，並跳過 `sample-` 開頭的範例稿。

所有 `audiobook` 指令都由 `/content/.venv/bin/audiobook` 執行，不會退回 Colab 的系統 Python。

## 四、斷線與中斷保護機制 (Resume Safety)

- **分段檢查點**：管線以 300~400 字為一個 chunk 進行生成，每完成一個 chunk 就立即寫入磁碟並更新 SHA-256 manifest。
- **免重複生成**：若遇到 Colab 閒置斷線或網路中斷，重新連線後直接再次執行同一個生成單元格。管線會讀取現有 manifest，比對內文雜湊，自動跳過所有已完成的 chunk，僅從中斷點繼續合成。

## 五、完成後回到本地的發布流程

當 Colab 的批次生成完成後，所有成品都在 Google Drive 的 `audiobook-workspace/output/`：

1. **下載音檔**：將 `output/` 內的章節 `.wav` 下載回本機 `/Users/howard/Downloads/幽靈的禮物/volume-price-analysis-en-chapters/zh-simplified-tts/audio/`。
2. **有聲書轉檔 (Apple Books M4A)**：參考 [`docs/apple-audiobook-conversion.md`](apple-audiobook-conversion.md)，使用 `ffmpeg` 轉成包含中繼資料的 AAC `.m4a` 並匯入「音樂」App。
3. **私人 Podcast 串流發布 (Cloudflare R2)**：在本機執行既有的發布腳本：

   ```bash
   python "/Users/howard/Downloads/幽靈的禮物/volume-price-analysis-en-chapters/zh-simplified-tts/publish_podcast.py"
   ```

   腳本會將章節上傳到 Cloudflare R2 `howard-audiobooks`，並更新線上 RSS feed (`feed.xml`)。
