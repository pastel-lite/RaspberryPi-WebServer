from flask import Flask, render_template
from model.led_db import LedDB
import RPi.GPIO as GPIO              
import config

app = Flask(__name__)
led_db = LedDB()
LED = config.LED_PIN                 

GPIO.setwarnings(False)
GPIO.setmode(GPIO.BOARD)
GPIO.setup(LED, GPIO.OUT, initial=GPIO.LOW)

@app.route("/")
def home():
    cur = GPIO.input(LED)
    return render_template("index.html", status = cur)

@app.route("/on", methods=["POST"])
def led_on():
    try:
        GPIO.output(LED, GPIO.HIGH)
        led_db.add(LED, 1)
        return "ok"
    except:
        return "fail", 500

@app.route("/off", methods=["POST"])
def led_off():

    try:
        GPIO.output(LED, GPIO.LOW)
        led_db.add(LED,0)
        return "ok"
    except:
        return "fail", 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=config.PORT)

