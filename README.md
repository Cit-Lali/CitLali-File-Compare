# CitLali-File-Compare
A strong file management that can compare difference between files and update files!!!!🫨👍🩵 <br>

Windows 上的本機檔案瀏覽與媒體預覽工具。

## 啟動

首次使用時，請在專案資料夾用 Python 3.12 建立環境並安裝套件。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

安裝完成後，從 Windows 檔案總管雙擊 `Launch.cmd`，程式會使用專案內的 Python 啟動。

## 打包 Windows 版本

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe build.py
```

單一執行檔位於 `https://github.com/Cit-Lali/CitLali-File-Compare/releases`。若已安裝 Inno Setup，可執行
`.\.venv\Scripts\python.exe build.py --installer` 產生 `dist/CitLali File Compare Setup.exe`，
或在 EXE 建置完成後用 Inno Setup 開啟 `installer.iss` 編譯。安裝時預設勾選桌面捷徑，
解除安裝時會移除目前使用者的比對快取。

## 操作

- 正式版啟動時會顯示一個空白分頁。可在分頁內輸入資料夾路徑後按 Enter，或按「瀏覽」選擇資料夾。按分頁列上的「+」可新增分頁，選到已開啟的資料夾會切回原分頁。
- 每個分頁的左側會顯示資料夾與檔案。資料樹會隨檔案總管的變動自動更新。
- 每次按「比對」會執行一次，以左起第一個已開啟的資料夾為 A，第二個為 B。各分頁只列出本地檔案，比對後會標色並展開差異。從檔案總管移入的檔案會展開並以黃色標記，下次比對後依結果著色。確認後按「更新」才會同步，並驗證新複製的檔案。
- 頁籤可拖曳排序。最左邊已開啟資料夾的頁籤會顯示紫色皇冠，代表比對的主資料夾，預覽位於上方。關閉主分頁後，下一個資料夾會接替。
- 比對時按鈕左側會轉圈，滑鼠移到圈上可查看進度和已確認的容量。首次比對大型檔案需要讀取內容。程式會保留已確認的結果，重開後仍可沿用未變更檔案的結果。
- 更新後可按「回溯」恢復 B 更新前的狀態。加回檔案後，可選「全部回溯」撤銷更新與所有加回，或選「取消加回」只撤銷最近一次加回。
- 更新時從 B 移出的項目會保留備份。完成後會新增「更新後移出的檔案」分頁，上方顯示移出來源，可在資料樹中勾選整組資料加回 A 和 B。遇到同名項目會加上編號，保留兩邊現有的檔案。
- 右側預覽區獨立於分頁，切換分頁時會保留目前的預覽。參與比對的兩個分頁依分頁列順序顯示在上方和下方，兩區可拖曳調整高度。
- 同路徑且大小相同的檔案會直接逐位元組比對。其餘檔案以大小和 SHA-256 找出改名或搬移的候選，再逐位元組確認。預覽會將變更的路徑名稱標成玫瑰粉色，同路徑但內容不同的版本也能在預覽中比較。
- 點選檔案可預覽，Ctrl 可加選，Shift 可選取範圍。資料樹支援 Ctrl+A 全選、Ctrl+C 複製、Ctrl+X 剪下、Ctrl+V 貼上，A、B 分頁之間也可以使用。Ctrl+Z 可撤銷最近的移動、貼上、新增資料夾或拼接。
- 可將檔案或資料夾拖到同一分頁的資料夾或根目錄。拖曳時會顯示半透明的項目影像。「新增資料夾」會在選取的資料夾內建立子資料夾，選取檔案時則會在該檔案所在的資料夾建立。
- 右側顯示圖片或影片的原始解析度。點影片檔名會播放，可點擊或拖曳進度條和音量條。
- 選取項目後可移動，或按 Delete 刪除。永久刪除前會顯示確認。選取兩張圖片時可左右拼接成新圖。

## 測試模式

將 `app.py` 頂端的 `TEST_MODE` 改成 `True`，再執行 `app.py`。改回 `False` 即可切回正式版。

測試模式會在啟動時自動開啟 `sample_compare/A` 和 `sample_compare/B`。「重設測試資料」可還原原始資料夾結構、文字檔和測試圖片。

Readme目前亂寫的 看看就好!!!!🤪
