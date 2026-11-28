import matplotlib.pyplot as plt
import tkinter as tk
import title
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent

class main:
    Categorys = [ plt.scatter, plt.plot ]
    Categorys_name = [ "散布圖", "折線圖" ]
    def main( Category, screen, data, table ):
        
        Buttons = []
        for i in range( len(main.Categorys) ):
            Buttons.append( tk.Button(screen,
                                      text = main.Categorys_name[i],
                                      bg = "red",
                                      width=10,
                                      command=lambda cat = i: main.button_command(Category, screen, cat, data, table)
                                      ) ) 
            Buttons[-1].place(x=200 + i*100, y=850)
    
    
    def button_command( Category, screen, Cat, data, table ):
        title_Canva_type_path = BASE_DIR / "title" / "Canva_type.txt"
        Canva_type_path = BASE_DIR /  "Canva_type.txt"
        
        plt.clf()
        main.Categorys[Cat](data[0],data[1])
        with open( file = title_Canva_type_path, mode = "wt", encoding = "utf-8" ) as txt:
            print( main.Categorys_name[Cat], end = "", file = txt )
        
        with open( file = Canva_type_path, mode = "wt", encoding = "utf-8" ) as txt:
            print( main.Categorys_name[Cat], end = "", file = txt )
        plt.xlabel("Speed")
        plt.ylabel("Time")
        plt.grid( True )
        # import Linear_Regression
        # Linear_Regression.main( Category, table )
        table.draw()
        title.main( screen )
    
