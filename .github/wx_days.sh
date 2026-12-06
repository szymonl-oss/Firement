#!/usr/bin/env bash
# Liczba dób w wx_skill (0, gdy tabeli nie ma) — bezpiecznik potoku wx-hourly.
$PG psql -U pozoga -d pozoga -tAc "SELECT count(DISTINCT day) FROM wx_skill" 2>/dev/null || echo 0
