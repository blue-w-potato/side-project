import tkinter as tk
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CATEGORY_PATH = BASE_DIR / "title" / "Category.txt"
CANVA_TYPE_PATH = BASE_DIR / "title" / "Canva_type.txt"


def main( screen ):
    with open( file = CATEGORY_PATH, mode = "r", encoding = "utf-8" ) as txt:
        title_1 = txt.readline()
    with open( file = CANVA_TYPE_PATH, mode = "r", encoding = "utf-8" ) as txt:
        title_2 = txt.readline()

    title = tk.Label(
                    screen,
                    text = title_1+"\t"+title_2,
                    font = ('PMingLiU',20,'bold'),
                    bg = "white"
                    )
    title.place( x = 600, y = 200 )