from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ORIGINAL_DATA_DIR = BASE_DIR / "original_data"
CSV_PATH = BASE_DIR / "csv_data" / "original_data.csv"


def main():
    # 取得目錄中的檔案清單
    data_name = sorted( p.name for p in ORIGINAL_DATA_DIR.iterdir() )

    # 讀取原始資料
    data = []
    with open( ORIGINAL_DATA_DIR / data_name[0], mode = "r", encoding = "utf-8" ) as original_data:
        for line in original_data:
            data.append( line[:-4] )

    # 處理資料
    csv_data = []
    for i in data:
        if ";" in i:
            csv_data.append( ",".join( i.split( ";" ) ) )
        else:
            csv_data.append( i )

    # 存檔
    CSV_PATH.parent.mkdir( parents = True, exist_ok = True )
    with open( CSV_PATH, mode = "wt", encoding = "utf-8" ) as new_data:
        for i in csv_data:
            print( i, file = new_data )