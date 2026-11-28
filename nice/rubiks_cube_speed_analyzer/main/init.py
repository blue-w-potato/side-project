import get_original_data
import Canva_type_Buttons
import matplotlib.pyplot as plt
import WB_trainning
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

def main( retrainning, screen, table ):
    if  retrainning:
        WB_trainning.Trainning()

    category_path = BASE_DIR / "title" / "Category.txt"
    canva_type_path = BASE_DIR / "title" / "Canva_type.txt"

    with open( file = category_path, mode = "wt", encoding = "utf-8" ) as txt:
        print( get_original_data.get_Categorys()[0], end = "", file=txt )
    with open( file = canva_type_path, mode = "wt", encoding = "utf-8" ) as txt:
        print( Canva_type_Buttons.main.Categorys_name[0], end = "", file=txt )

    data = get_original_data.get_data( get_original_data.get_Categorys()[0] )
    Canva_type_Buttons.main.Categorys[0]( data[0], data[1] )
    plt.grid( True )
    import datas
    datas.show_datas( screen, data[1] )
    plt.draw()
    # 繪製圖表

    # 標題
    import title
    title.main( screen )

    # 選擇模式
    import Category_Buttons
    Canva_type_Buttons.main.main( get_original_data.get_Categorys()[0], screen, [ [], [] ], table)
    Category_Buttons.main.main( screen, table )