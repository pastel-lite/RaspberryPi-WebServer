import pymysql
import config


def get_connection():
    """데이터베이스 연결을 만들어 돌려줌 (5차시와 같은 코드)"""
    return pymysql.connect(
        host=config.DB_HOST,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        db=config.DB_NAME,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor
    )


class LedDB:
    """LED 기록을 다루는 계층"""

    def add(self, pin, is_on):
        conn = get_connection()
        try:
            with conn.cursor() as cursor:
                sql = "INSERT INTO led_record (pin, is_on) VALUES (%s, %s)"
                cursor.execute(sql, (pin, is_on)
                               )
            conn.commit()
        finally:
            conn.close()

    def show():
        conn = get_connection()
        try:
            with conn.cursor() as cursor:
                sql = "select * from led_record where pin = %s order by id desc limit 10"
                cursor.execute(sql, (pin, is_on)
                               )
            conn.commit()
        finally:
            conn.close()
