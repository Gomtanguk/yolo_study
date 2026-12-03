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

## 내 그림으로 바꾸기
- `skin/character.png` : 캐릭터 (투명 배경, 머리~몸통 윗부분. 아래쪽은 책상이 가림). 필수
- `skin/character_typing.png`, `skin/character_blink.png` : 타이핑 중 / 눈 깜빡임 (선택)
- `reactions/*.png|jpg|gif` : 연타 시 팝업할 이미지

직접 그렸거나 사용 권한이 있는 이미지를 넣으세요. 팔·키보드·마우스는 코드가 그 위에 그립니다.

## 조작
왼쪽 드래그: 이동 / 우클릭: 크기 · 말풍선 · 리액션 테스트 · 종료
