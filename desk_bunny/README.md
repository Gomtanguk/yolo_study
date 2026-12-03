# desk_bunny 🐰

마우스를 움직이면 책상 위 마우스를 같이 움직이고, 키보드를 치면 왼손으로 키보드를 탕탕 치는 데스크톱 토끼 (Ubuntu).

![preview](preview.png)

## 설치
```bash
sudo apt install python3-venv libxcb-cursor0
python3 -m venv ~/.venvs/bunny && source ~/.venvs/bunny/bin/activate
pip install -r requirements.txt
```

## 실행
```bash
echo $XDG_SESSION_TYPE           # x11 인지 wayland 인지 확인
python3 desk_bunny.py            # 자동 선택 (x11→pynput, wayland→evdev)
python3 desk_bunny.py --demo     # 입력 없이 데모
python3 desk_bunny.py --no-text  # 친 글자 말풍선 숨김
```
- **X11 (Ubuntu on Xorg)**: 그대로 동작.
- **Wayland (Ubuntu 22.04+ 기본)**: 보안상 다른 앱 입력을 못 엿봐서 evdev로 `/dev/input`을 직접 읽음.
  ```bash
  sudo usermod -aG input $USER   # 후 로그아웃/로그인
  ```
  주의: input 그룹은 모든 키 입력을 읽을 수 있는 권한입니다.

## 조작
- 왼쪽 드래그: 창 이동 / 우클릭: 크기·말풍선·종료 메뉴
