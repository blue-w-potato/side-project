import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
read_data = None

def get_Categorys() -> list:
    global read_data
    csv_path = BASE_DIR / "csv_data" / "original_data.csv"
    read_data = pd.read_csv( csv_path )
    read_data = pd.DataFrame( read_data, index = [ i for i in range( 1, read_data.size+1 ) ] )
    Categorys = pd.Series(list(set(list(read_data[ "Category" ]))))
    return sorted(list(Categorys[[ not i for i in list(Categorys.isnull()) ]]))

def get_data( Category ) -> tuple:
    import matplotlib.pyplot as plt
    data = read_data[ "Time(millis)" ][[read_data[ "Category" ][i] == Category for i in range( 1, 1+read_data["Category"].size )]]
    data = data/ 1000
    return ( pd.Series( range(data.size) ), data)