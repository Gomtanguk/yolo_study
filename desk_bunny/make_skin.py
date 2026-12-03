#!/usr/bin/env python3
"""
make_skin.py — 가지고 있는 캐릭터 이미지를 desk_bunny 스킨으로 변환

  python3 make_skin.py 캐릭터.png                       # → skin/character.png
  python3 make_skin.py 치는모습.png --as typing          # → skin/character_typing.png
  python3 make_skin.py 눈감은.png  --as blink            # → skin/character_blink.png
  python3 make_skin.py 짤.jpg      --as reaction         # → reactions/짤.png (배경 유지)

처리 내용
  1) 배경 제거 : rembg가 설치돼 있으면 AI 누끼, 없으면 네 모서리 색 기준 flood fill
                 (흰 배경/단색 배경 이미지면 flood fill로 충분)
  2) 여백 자르기 : 투명 영역 trim
  3) 크기 맞추기 : 긴 변 600px
  --crop-bottom 0.3 처럼 주면 아래 30%를 잘라냄 (전신 그림 → 상반신만 책상 위에)
"""
import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent


def remove_bg_floodfill(img: Image.Image, thresh: int) -> Image.Image:
    img = img.convert("RGBA")
    w, h = img.size
    marker = (255, 0, 255, 0)            # 투명 + 표시용 색
    for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if img.getpixel(xy)[3] == 0:
            continue
        ImageDraw.floodfill(img, xy, marker, thresh=thresh)
    px = img.load()
    for y in range(h):
        for x in range(w):
            if px[x, y] == marker:
                px[x, y] = (0, 0, 0, 0)
    return img


def remove_bg(img: Image.Image, thresh: int) -> Image.Image:
    try:
        from rembg import remove        # pip install rembg (선택)
        print("[make_skin] rembg로 배경 제거")
        return remove(img).convert("RGBA")
    except ImportError:
        print("[make_skin] rembg 없음 → 모서리 색 기준 flood fill")
        return remove_bg_floodfill(img, thresh)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", type=Path)
    ap.add_argument("--as", dest="kind", default="character",
                    choices=["character", "typing", "blink", "reaction"])
    ap.add_argument("--keep-bg", action="store_true", help="배경 제거 안 함")
    ap.add_argument("--thresh", type=int, default=40, help="flood fill 색 허용 오차 (기본 40)")
    ap.add_argument("--crop-bottom", type=float, default=0.0, help="아래쪽 잘라낼 비율 0~0.8")
    ap.add_argument("--size", type=int, default=600, help="긴 변 픽셀")
    args = ap.parse_args()

    img = Image.open(args.image)
    img.seek(0)                          # GIF면 첫 프레임
    img = img.convert("RGBA")
    if args.kind != "reaction" and not args.keep_bg:
        img = remove_bg(img, args.thresh)
    if args.crop_bottom > 0:
        img = img.crop((0, 0, img.width, int(img.height * (1 - min(args.crop_bottom, 0.8)))))
    bbox = img.getchannel("A").getbbox()
    if bbox:
        img = img.crop(bbox)
    s = args.size / max(img.size)
    if s < 1:
        img = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)

    if args.kind == "reaction":
        out = HERE / "reactions" / (args.image.stem + ".png")
    else:
        name = "character" if args.kind == "character" else f"character_{args.kind}"
        out = HERE / "skin" / f"{name}.png"
    out.parent.mkdir(exist_ok=True)
    img.save(out)
    print(f"[make_skin] 저장: {out}  ({img.width}x{img.height})")
    if args.kind != "reaction":
        print("  실행: python3 desk_bunny.py --skin ./skin")


if __name__ == "__main__":
    sys.exit(main())
