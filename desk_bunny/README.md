# desk_bunny 🐰

둥근 책상 앞에 앉아서 **내가 누른 키를 미니 키보드의 같은 자리에서 그대로 쳐 주는** 데스크톱 펫 (Ubuntu).

![preview](preview.png)

- 키 입력 → 같은 위치 키캡에 불이 들어오고, 왼쪽 절반은 왼손, 오른쪽 절반은 오른손이 침 (한글 두벌식 자모도 같은 자리)
- 마우스 이동/클릭 → 오른손이 책상 위 마우스를 같이 움직이고, 버튼이 눌림
- 빠르게 연타 → 리액션 팝업 (`reactions/` 폴더의 이미지 중 랜덤, 비어 있으면 기본 "타닥!!" 이펙트)
- 작업표시줄 바로 위에 붙어서 뜨고, 포커스를 뺏지 않음

## 설치 / 실행
```bash
sudo apt install python3-venv libxcb-cursor0
python3 -m venv ~/.venvs/bunny && source ~/.venvs/bunny/bin/activate
pip install -r requirements.txt

python3 desk_bunny.py              # x11 → pynput, wayland → evdev 자동 선택
python3 desk_bunny.py --demo       # 입력 없이 데모
python3 desk_bunny.py --no-text    # 친 글자 말풍선 숨김 (비번 입력/화면공유 시)
python3 desk_bunny.py --skin ./skin --reactions ./reactions
```

**Wayland(22.04+ 기본)**: 다른 앱 입력을 볼 수 없게 막혀 있어서 `/dev/input`을 직접 읽습니다.
`sudo usermod -aG input $USER` 후 재로그인 (이 그룹은 모든 키 입력을 읽을 수 있는 권한이라는 점 유의).
또는 로그인 화면에서 "Ubuntu on Xorg"를 선택하면 그냥 됩니다.

## 내 그림으로 바꾸기 (스킨)
가지고 있는 캐릭터 이미지를 변환 도구로 넣으면 됩니다. 흰 배경/단색 배경은 자동으로 지워지고, 여백 자르기·크기 맞춤까지 해 줍니다.
```bash
python3 make_skin.py 캐릭터.png                    # → skin/character.png (필수)
python3 make_skin.py 치는표정.png --as typing       # 선택: 타이핑 중 표정
python3 make_skin.py 눈감음.png  --as blink         # 선택: 눈 깜빡임
python3 make_skin.py 짤.jpg      --as reaction      # 연타 시 팝업 이미지
python3 desk_bunny.py --skin ./skin
```
- 전신 그림이면 `--crop-bottom 0.3` 으로 아래를 잘라 상반신만 책상 위에 보이게
- 배경이 복잡하면 `pip install rembg` 해두면 AI 누끼로 자동 전환
- 손 색은 스킨에서 자동 추출. 안 맞으면 `--paw-color '#f3e2c7'`
- `skin/`, `reactions/` 안의 이미지는 `.gitignore` 처리돼 있어 커밋되지 않음

## 조작
왼쪽 드래그: 이동 / 우클릭: 크기 · 말풍선 · 리액션 테스트 · 종료

## 파트 조립 모드 (`--parts`)
같은 캔버스 크기로 내보낸 투명 PNG 레이어를 겹치고, 움직이는 부분만 코드가 처리합니다.
```
parts/
  body.png  table.png  props.png  face.png  mouth.png  mouth_open.png  mouse.png  front.png
  parts.json   # 눈 위치/크기, 키보드 네 모서리(모델 TL,TR,BR,BL 순), 팔 어깨·손 위치, 마우스 이동 범위
```
```bash
python3 desk_bunny.py --parts ./parts
```
- 눈동자는 커서를 따라가고 깜빡임, 마우스 레이어는 내 마우스를 따라 이동, 팔이 마우스를 잡고 따라감
- 누른 키는 키보드 레이어 위 같은 자리에 하늘색으로 빛남
- 펫을 클릭(콕!)하면 `mouth_open.png`로 바뀌고 통통 튐
- `parts/`는 `.gitignore` 처리됨
