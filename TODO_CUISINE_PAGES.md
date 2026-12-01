# 待辦筆記：picOrganize GitHub Pages 版接通「小灶私廚草稿匣」

- **記錄時間**：2026-11-22
- **目標**：讓部署於 GitHub Pages 的 `mobile_app/index.html`（非本機 8766 版）解鎖 `APP_PIN` 後，可直接一鍵上傳封面圖並建立小灶私廚文章草稿（`DRAFT`）。
- **已確認現況與憑證**：
  - 小灶 Cloud Run 後端（`https://cuisine-backend-382473631041.asia-east1.run.app`）已有支援 `X-API-KEY` 認證的 `/api/v1/upload` 與建草稿 API。
  - 本機 `C:\AI\picOrganize\.env` 已有 `CUISINE_API_BASE` 與 `CUISINE_API_KEY`。
- **待執行步驟**：
  1. 請老闆於 GitHub `Wei-Jie/picOrganize` → Settings → Secrets and variables → Actions 新增 1 個 Secret：`CUISINE_API_KEY`（值同本機 `.env`）。
  2. 修改 `C:\AI\picOrganize\.github\workflows\pages.yml`，將 `CUISINE_API_KEY`（與 `CUISINE_API_BASE`）納入 `APP_PIN` 加密的 `ENCRYPTED_VAULT`。
  3. 檢查 `C:\AI\NEW_JWKL_CUISINE` Cloud Run 後端 CORS 是否允許 `https://wei-jie.github.io` 網域；若無則補上並重部署。
  4. 於 `C:\AI\picOrganize\mobile_app/index.html` 加入「🍱 發表至小灶私廚草稿匣」按鈕與圖片上傳／建草稿串接邏輯，push 觸發 GitHub Actions 部署。
