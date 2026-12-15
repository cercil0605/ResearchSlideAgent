# 09 トラブル対応

## どこで止まったか

```mermaid
flowchart TD
    A[うまくいかない] --> B{AIがツールを<br/>見つけられない?}
    B -->|はい| B1[make doctor → エージェントを再起動<br/>ChatGPT通常チャットは非対応]
    B -->|いいえ| C{エラーコードが出た?}
    C -->|はい| D[下の表で探す]
    C -->|いいえ| E{get_job が<br/>queued のまま?}
    E -->|はい| E1[別のジョブが動いている。待つ<br/>remote なら worker が動いているか確認]
    E -->|いいえ| F[completed でも見た目が悪い<br/>→ get_slide_preview で見て設計書を直す]
```

## エラーコード

| コード | 意味 | どうする |
|---|---|---|
| **資料** | | |
| `LOCAL_PATH_NOT_ALLOWED` | 読めないフォルダのファイル | 許可フォルダ（`~/Downloads` など）に置くか `RSA_INPUT_DIRS` を変える |
| `LOCAL_PATH_NOT_ABSOLUTE` / `LOCAL_FILE_NOT_FOUND` | パスの指定ミス | 絶対パスで渡す |
| `PROJECT_FILE_LIMIT` / `PROJECT_ASSET_LIMIT` | 資料10件・図80件・合計100 MiB を超えた | 新しい作業場所を作る |
| `ATTACHMENT_ORIGIN_NOT_ALLOWED` | 添付の取得先が許可されていない | `RSA_ATTACHMENT_HOSTS` を確認 |
| `ATTACHMENT_HTTP_*` / `ATTACHMENT_TIMEOUT` | 添付の取得に失敗 | ChatGPT で添付し直す。ログインの問題ではない |
| `PDF_DPI_INVALID` / `PDF_REGION_INVALID` | 画像化・切り抜きの指定ミス | 解像度は72〜300、範囲は0〜1 |
| `PDF_TEXT_EXTRACTION_FAILED` | Unicode対応表のないCIDフォントの本文をPopplerで抽出できない | `pdftotext`とCMapデータ（Debianでは`poppler-data`）を確認する。文字化けした本文から内容を推測しない |
| `FIGURE_ID_INVALID` | `crop_pdf_region(figure=…)` の書き方が違う | `read_paper` の `figures` にある `Fig. 3`・`Table 2` の形で渡す |
| `FIGURE_NOT_FOUND` | その番号の図題が PDF で見つからない | `read_paper` の一覧を見直す。なければ `render_pdf_page` で見て page と region を渡す |
| `FIGURE_REGION_UNKNOWN` | 図の範囲を推定できない（表、文字だけのアルゴリズムなど） | `render_pdf_page` で見て page と region を渡す。表は `table_spec` で作る |
| `PART_INVALID` | `read_paper` か `get_authoring_context` の part が範囲外 | 1 から返事の `parts` までを読む |
| **設計書** | | |
| `NEEDS_INPUT` | 対話で返事を待つ重要な質問が未回答、または対象ページが変わった | get_authoring_reviewで対象を読み、回答・明示的な保留/省略を記録する。合意した変更の反映後はapplied_question_idsで結ぶ。保存や過去成果物の閲覧はできる |
| `REVIEW_VERSION_CONFLICT` / `REVIEW_VERSION_NOT_FOUND` | レビューの版が古い、または指定版がない | get_authoring_reviewでレビューの版を確認。設計書の版とは別 |
| `REVIEW_SOURCE_NOT_FOUND` | 根拠や受領資料が別プロジェクトか未登録 | この作業場所へ登録したsource_idを使う |
| `REVIEW_DUPLICATE_TOPIC` / `REVIEW_QUESTION_LIMIT` | 同じ論点を別IDで聞く、または質問数を超える | 同じquestion_idを再利用。初回3問、後の対話は2問まで。資料の所在確認も初回の数に含める |
| `REVIEW_DEFAULT_NOT_ALLOWED` / `REVIEW_DEFER_REASON_REQUIRED` / `REVIEW_MODE_REASON_REQUIRED` | 対話の回答待ちを既定値等へ無言で変更した | ユーザーの回答・保留判断・モード変更の指定を記録する |
| `REVIEW_APPLY_INVALID` / `REVIEW_QUESTION_NOT_FOUND` / `REVIEW_OUTLINE_REQUIRED` | 未保存の設計書や未記録の質問を参照した | 質問・骨組み・回答を記録し、設計書を保存してから対応を結ぶ |
| `REVIEW_CHANGED_REENQUEUE` | 失敗ジョブ作成時と現在の回答版が違う | 現在の設計書とレビューでenqueueし直す。古い成果物に新しい回答を反映済みとしない |
| `Sourced visual requires a citation` / `Slide source references require citations` | 表・説明図・本文の引用がない | 元PDFの著者・年を登録し、table・diagram・本文欄名をtarget_idにする。自己研究の画像向け省略を他の対象へ広げない |
| `Citations require verified author/year` | 引用の著者・年が未指定 | 原文で確認して`set_source_metadata`で登録する。PDFの内容を筆者作成・筆者提供として扱わない |
| `Citation target does not exist` | 引用の対象IDが違う | 画像はimage_referencesのid、表はtable、説明図はdiagram、本文は欄名。slide_idを使わない |
| `SPEC_VERSION_CONFLICT` | 版番号が古い | `get_project` で最新の版を見てから保存 |
| `SOURCE_METADATA_MISMATCH` | 引用の著者・年が登録と違う | `set_source_metadata` で論文どおりに設定 |
| `SOURCE_ALREADY_REFERENCED` | 使用中の資料の著者・年は変えられない | 正しい資料を登録し直して設計書を直す |
| `FIGURE_NUMBER_REQUIRED` | 切り抜いた図の図題・切り抜きの記録（`figure=` で切った図）・引用の locator のどれにも図番号がない。または番号を足すと図題が200字を超える | `crop_pdf_region(figure=…)` で切り直すか、図題か locator に `Fig. 3`・`Table 2` などを書く。長い図題は短くする |
| `SPEC_REQUIRED` | 保存済みの設計書がないのに `patch_slides` を呼んだ | 最初の1回は `save_slide_spec` で全体を保存する |
| `PATCH_EMPTY` | `patch_slides` に変更も削除も確認リストもない | `slides`、`remove_slide_ids`、`author_requests`のいずれかを渡す |
| `PATCH_DUPLICATE_SLIDE_ID` | 同じ `slide_id` を2回送った、または同じページを差し替えと削除の両方に入れた | 1ページは1回だけ、どちらか一方に入れる |
| `SLIDE_NOT_FOUND` | 消そうとした `slide_id` が保存済みの設計書にない | `get_project` で今の設計書の `slide_id` を確かめる |
| `TEMPLATE_CHANGED_RESAVE_REQUIRED` | 正本が更新された | 設計書を保存し直す |
| **生成** | | |
| `LAYOUT_REQUIRES_USER_CHANGE` | 収まらないなど、配置の問題 | `output.problems` の全ページ・枠の指摘を直して保存し直す。`output.guidance` は短い説明 |
| `TEXT_OVERFLOW` / `TABLE_OVERFLOW` | 文字・表が枠に入らない | 各項目の`fix_example`と配布ルールF02の順序で修正する |
| `TABLE_COLUMNS` | 表が6列以上 | 5列以下にする |
| `DIAGRAM_LABEL_OVERLAP` | 矢印のラベル同士が候補位置でも重なる | 条件を箱の中へ移すか、意味の区切りで図を分ける |
| `USER_JOB_LIMIT` | 自分のジョブがまだ動いている | 終わるまで待つ |
| `RETRY_LIMIT_OR_NOT_FAILED` | 3回試した、または失敗していない | 設計書を直して新しく生成 |
| `IO_FAILURE` | 一時的な読み書きの失敗 | 自動で再挑戦される。続くなら `retry_job` |
| `PROJECT_NOT_FOUND_OR_EXPIRED` | 7日たった、または ID 違い | 新しく作る |
| **完成画像** | | |
| `PREVIEW_BUSY` | 別の処理中 | 少し待って再度呼ぶ |
| `PREVIEW_RENDER_FAILED` | 画像化に失敗（PPTX は無事） | `retry_job` に `preview_job_id` を渡す |
| **手直し PPTX** | | |
| `EDIT_CONFLICT` | 登録後に図形が変わった | `inspect_uploaded_pptx` からやり直す |
| `UNSUPPORTED_SHAPE` / `UNSUPPORTED_RICH_TEXT` | 変えられない種類の文字 | PowerPoint で手で直す |
| **remote の認証** | | |
| HTTP 401 `unauthorized` | 本人証明がない・無効 | ChatGPT で接続し直してログイン。[04](04-auth.md) |
| 起動時に止まる | 環境変数が足りない | エラー文の変数を `.env` に設定。[08](08-operate.md) |

コードの全リストは `src/research_slide_agent/` 内を `grep` すると見つかります。

保存を止めない内容指摘（`THESIS_THREAD_REVIEW`、`UNEXPECTED_RESULT_DROPPED`、`METHOD_EXAMPLE_MISSING`、
`STIMULUS_MISSING`、`COVER_NAME_ORDER`、`AFFILIATION_ABBREVIATED`、`CITATION_FORMAT`、
`SELF_CITATION_REVIEW`、`SUMMARY_KEY_VISUAL_MISSING`、`TABLE_SOURCE_REVIEW`、`PLAN_RESULT_REVIEW`、`EMPHASIS_OVERUSE`、`CONTENT_DROPPED_ON_FIX`、`QUANTITY_DROPPED_ON_FIX`）の意味は[06](06-content.md)にあります。
`slide_id`と`slot`で場所を確認し、`evidence`と`fix_example`を見て本文・対応付けを直してください。
`deterministic=false`は見直す候補です。元論文を確認し、指摘を消すためだけに事実を追加しないでください。
`CONTENT_DROPPED_ON_FIX`の`slide_id`は修正前の掲載先です。削除したページの場合もあります。
`evidence`の文を確認し、移動・言い換え先を照合します。文字列の不在の指摘であり、意味の消失をサーバーが判断したものではありません。

## はみ出しの量を読むには

保存時は `authoring_feedback.pages[].fit_problems`、生成失敗時は `get_job.output.problems` を見ます。

| 項目 | 読み方 |
|---|---|
| `page` / `slide_id` | 生成失敗時のページ番号と設計書のID |
| `target` | 直す枠名、`table`、図の箱や矢印のID |
| `lines_needed` / `lines_available` | 現在の文章に必要な行数と、同じ段落数で入る行数の概算 |
| `paragraphs` / `box_inches` | 段落数、文字枠の幅・高さ（インチ） |
| `rows` / `max_body_rows` | 本文行数と、見本の最小行高で入る上限 |
| `height_needed_inches` / `height_available_inches` | 折り返し後の表の必要高さと使える高さ |
| `wrapped_rows` | 見本の本文行高より高くなった行（本文の先頭が1） |
| `fix_example` | 内容を保持する修正順序と注意。保存時の`LAYOUT_WILL_FAIL`にも付く |

原因によって返る項目は異なります。`guidance` は2,000文字までで、詳しい一覧は `problems` に入ります。`output` は文字列ではなくJSONオブジェクトなので、もう一度JSONとして読み直す必要はありません。
