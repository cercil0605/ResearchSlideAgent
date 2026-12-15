# 03 実装の地図

各入口を、どのファイルが実装しているかです。コードは `src/research_slide_agent/` にあります。

## ファイルのつながり

```mermaid
flowchart TD
    CLI[cli.py<br/>起動コマンド] --> APP[app.py<br/>HTTP・ログイン画面]
    CLI --> SRV
    APP --> AUTH[auth.py<br/>認証]
    APP --> SRV[server.py<br/>MCPの入口]
    SRV --> RULES[rules.py<br/>ルール配布]
    SRV --> STORE[store.py<br/>保存・版・ジョブ]
    SRV --> FILES[files.py<br/>資料の検査・抽出]
    SRV --> PDF[pdf_assets.py<br/>PDFの画像化・切り抜き]
    SRV --> PREV[previews.py<br/>完成画像]
    STORE --> MODELS[models.py<br/>設計書の型]
    STORE --> PROTO
    PROTO --> CONTENT[content_feedback.py<br/>本文照合の指摘]
    WORKER[worker.py<br/>ジョブ実行] --> STORE
    WORKER --> ENGINE[engine.py<br/>生成・画像化・部分修正]
    ENGINE --> PROTO[prototypes.py<br/>見本ページの複製・検査]
    RULES --> REF[(plugins/.../references/<br/>ルール4文書)]
    PROTO --> TPL[(templates/<br/>正本PPTX + 対応表)]
```

## 入口と実装

| 入口 | 主な実装 |
|---|---|
| `get_authoring_context` | `rules.py` の `authoring_context()` を `round_trips.py` の `authoring_context_part()` が part に分け、次の取得先を示す`reading_instruction`を付ける |
| `get_template_info` | `llm_view.py` の `template_info()` → `engine.py` の `template_info()` → `prototypes.py` の `capacity_catalog()`（配置ごとの容量、表の行数） |
| `create_project` / `get_project` | `store.py` の `create()` / `project()`。`server.py`が初回の入力例を付ける |
| `get_authoring_review` / `update_authoring_review` | `authoring.py`の分類・質問・判断・骨組みのモデル、`store.py`の版付き保存。通常チャットでの回答をLLMが転記する |
| `register_local_file` | `server.py` の `read_local_file()` → `store.py` の `register()` → `files.py` の `validate_file()` |
| `register_chatgpt_file` | `server.py` の `download_attachment()` → `store.py` の `register()` |
| `create_upload` | `auth.py` の `sign()`、受け口は `app.py` の `upload()` |
| `set_source_metadata` | `store.py` の `source_metadata()` |
| `read_paper` | `paper.py` の `read_paper()`（本文の分割、節、図・表の一覧）。Unicode対応表のないCIDフォントは`_poppler_pages()`で本文と位置を取得 |
| `read_source` | `files.py` の `extract()` |
| `render_pdf_page` / `crop_pdf_region` | `pdf_assets.py` の `render_page()`。`figure=` のときは `paper.py` の `find_figure()` で範囲を決める。`server.py`が画像・元PDF・引用のIDを結び付けた`slide_binding`を返す |
| `save_slide_spec` | `models.py` の型チェック → `store.py` の `save_spec()`（`figures.py` の `number_captions()` が切り抜き図の図題へ図番号を付ける。番号は切り抜きの記録、引用 locator の順に探し、なければ `FIGURE_NUMBER_REQUIRED`）→ `prototypes.py` の `authoring_feedback()` → `round_trips.py` の `compact_feedback()` で確認が必要なページだけにする |
| `patch_slides` | `round_trips.py` の `merge_slides()` で差し替え・追加・削除 → `store.py` の `save_spec()`。`compact_feedback()` は変更ページと節をまたぐ内容指摘を返す |
| `enqueue_generation` / `retry_job` | `store.py` の `enqueue()` / `retry()`。`wait` のときは `round_trips.py` の `wait_for()` で完成を待ち、`server.py` の `overview_sheets()` で一覧画像を作る |
| ジョブの実行 | `worker.py` の `process_one()` → `engine.py` の `generate()` → `prototypes.py` の `generate_prototypes()` |
| `get_job` / `get_preview` | `server.py` の `links()`（保存されたJSON文字列を `output` オブジェクトに戻す） |
| `get_slide_preview` | `previews.py` → worker が `engine.py` の `render()` |
| `get_generation_report` | 生成時に書いた `*.manifest.json` を返す |
| `inspect_uploaded_pptx` / `propose_pptx_patch` | `engine.py` の `inspect_pptx()` / `store.py` の `patch_plan()`、実行は `engine.py` の `patch_text()` |

## local と remote の違い

```mermaid
flowchart TB
    subgraph LOCAL[local: rsa local]
        direction LR
        LC[AIエージェント] -->|stdio| LP[1つのプロセス<br/>入口 + workerスレッド]
    end
    subgraph REMOTE[remote: rsa serve + rsa worker]
        direction LR
        RC[ChatGPTなど] -->|HTTPS| API[api<br/>入口・ログイン画面]
        API --- DB[(共有の保存場所)]
        DB --- WK[worker<br/>ネットワークなし]
    end
```

| | local | remote |
|---|---|---|
| つなぎ方 | 標準入出力（AI がプロセスを起動） | HTTPS の `/mcp` |
| 認証 | なし | あり（[04](04-auth.md)） |
| 資料の受け取り | 許可フォルダのパス | ChatGPT の添付、またはブラウザから |
| 成果物の渡し方 | 出力フォルダにコピーしてパスを返す | 10分有効のダウンロード URL |
| 無い入口 | `register_chatgpt_file`、`create_upload`、`show_viewer` | `register_local_file` |
| 共通 | 保存、生成、検査、テンプレート、ルール | 同左 |

local は `cli.py` の `run_local()` が、入口と worker を1つのプロセスで起動します。

保存時の `authoring_feedback()` は登録済み画像のパスも受け取り、生成と同じ `build_slide()` で配置を試します。枠・表・図の検査失敗は `engine.py` の `LayoutError.problems` に集めます。生成時は `generate_prototypes()` がページ番号を付け、`worker.py` の `process_one()` が `output.problems` に保存します。データベース内の `output` は従来どおりJSON文字列です。

`models.py`の`required_content_roles()`が発表段階ごとの必須役割を決めます。example・stimulusは推奨として分け、既存の設計書も受け付けます。
`content_feedback.py`の`content_warnings()`は本文・表、登録した著者、参照したPDFの本文を照合します。
PDF本文は`paper.py`の`inventory()`から取得し、読めない場合は刺激の有無を推測しません。
`server.py`の`read_paper()`はpart 1に`citation_setup`を付けます。本文のキャッシュとは別に毎回登録情報を読むので、`set_source_metadata`後は更新した著者・年が返ります。
`store.py`の`save_spec()`は`primary_source_id`がこの作業場所のPDFであることと、引用を省いた自己研究画像の切り抜き元を検査します。
同じトランザクション内で直前の保存JSONを`authoring_feedback(previous_spec=...)`へ渡し、
`content_feedback.py`の`dropped_content_warnings()`が本文・表の文を比較します。
全体保存と部分更新で共通の処理です。`round_trips.py`の`compact_feedback()`は、削除済みページの内容消失警告も残します。

素材の確認リストは`models.py`の`AuthorRequest`です。`SlideSpec.missing_author_requests()`が未入手だけを選び、その版のページ番号を付けます。
`worker.py`の`process_one()`が生成完了のoutputへ、`prototypes.py`の`generate_prototypes()`が生成報告へ同じ一覧を入れます。
`round_trips.py`の`merge_slides()`は確認リストだけの差し替えも受け付けます。
`AuthorRequest.request_id`を質問のauthor_request_idと関連付けられます。回答だけで素材を入手済みへ変える処理はありません。
`Store.enqueue()`は対話の重要な回答待ちを既存ジョブの再利用より前に検査し、使用するレビュー版をpayloadへ固定します。
`worker.py`はその版をoutputへ引き継ぎ、`server.py`の`get_generation_report()`は同じスナップショットを返します。
対象ページの内容ダイジェストで回答のstale候補を検出します。ページ番号の移動や別ページの変更は対象のダイジェストを変えません。
`store.py`の自作画像のattribution検査は、引用先が登録画像自身で、PDF切り抜きでないことを確かめます。

表の4・5列は`prototypes.py`の`table_column_widths()`で文字量を基に幅を配分し、`table_row_heights()`と`max_table_rows()`で最小行高と行数を計算します。
`clone_table()`が必要なセルを複製し、文字列は左、数値だけのセルは右へ揃えます。`replace_text()`はemphasis付きのランだけにthemeのaccent1を付けます。
`content_feedback.py`が本文・表の強調ランを数え、3ラン超を指摘します。

## なぜこうしたか

- local と remote で中身（保存・生成・検査）を共通にし、違いを「入口と出口」だけにしています。片方だけ直して食い違うのを防ぐためです。
- AI に見せるデータと、生成に使うデータを分けています。`get_template_info` は `llm_view.py` の `template_info()` が `engine.py` の結果から書式 XML・位置・部品名を外して返し、生成は対応表の全データを使い続けます。返す量は `scripts/measure_llm_payload.py` で測れます。
