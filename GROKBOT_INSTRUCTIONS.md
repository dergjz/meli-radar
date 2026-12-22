# Grok Bot instructions

Paste them in order. Do not move on until the previous one finishes correctly.

## 1. Install and check access

> Clone https://github.com/dergjz/meli-radar into a permanent folder. Do not modify the code. I will place the .env file in that folder myself; never display, copy or commit its contents. Once it is there, run `python -m unittest` and then `python -m meli_radar probe`. Send me the full output of both commands. Do nothing else.

## 2. First collection

> Run `python -m meli_radar collect`. Send me the output, data/panel.csv and data/summary.csv. Do not modify the code or fill in empty values.

## 3. Daily routine (only once the panel has been cleaned up)

> Every day at 6:00 a.m. Bogotá time, run `python -m meli_radar collect` in the project folder. If the exit code is 0, do not notify me. If it is 1 or 2, send me the output and the last 30 lines of data/radar.log. Do not fix the code on your own. On Sundays, send me data/summary.csv and a copy of data/radar.db.
