import get_original_data
import matplotlib.pyplot as plt
import tkinter as tk
import title
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent

class main:
    Categorys = get_original_data.get_Categorys()
    fig_types_button = []
    
    def button_command(selected_category, table, screen):
            data = get_original_data.get_data(selected_category)  # (times -> list, speeds -> list)
            
            category_path = BASE_DIR / "title" / "Category.txt"
            canva_type_path = BASE_DIR / "title" / "Canva_type.txt"
            
            with open( file = category_path, mode = "wt", encoding = "utf-8" ) as txt:
                print( selected_category, end = "", file = txt )
            with open( file = canva_type_path, mode = "wt", encoding = "utf-8" ) as txt:
                print( "--------- ", end = "", file = txt )
            title.main( screen )
            import datas
            datas.show_datas( screen, data[1] )
            import Canva_type_Buttons
            Canva_type_Buttons.main.main( selected_category, screen, data, table )
            
            
    def main( screen, table):
        for i, category in enumerate(main.Categorys):
            main.fig_types_button.append(tk.Button(
                screen,
                text=category,
                bg="lightblue",
                width=10,
                command=lambda cat=category: main.button_command(cat, table, screen)
            ))
            main.fig_types_button[-1].place(x=200 + i*100, y=120)