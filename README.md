# 📊 주식 시황 텔레그램 봇

뉴스 RSS 수집 → Gemini 분석 → 텔레그램 전송

## 설치

```bash
# 패키지 설치
pip3 install -r requirements.txt --break-system-packages

# 환경변수 설정
cp .env.example .env
nano .env   # API 키 입력
```

## 실행

```bash
# 테스트 실행
python3 market_bot.py

# 환경변수 파일로 실행
python3 market_bot.py
```

## 크론탭 등록 (평일 오전 8시 / 오후 3시)

```bash
crontab -e
```

아래 추가:
```
0 8,15 * * 1-5 export $(cat /home/user/.env | xargs) && python3 /home/user/market_bot.py >> /home/user/market_bot.log 2>&1
```

## 텔레그램 결과 예시

```
📊 주식 시황 브리핑
2025년 01월 15일 08:00 기준

🟢 시장 분위기: 강세
외국인 순매수 전환에 코스피 2,600 회복 시도

📌 핵심 이슈
📌 반도체 업종 반등
HBM 수요 확대 기대감에 삼성전자·SK하이닉스 동반 강세...

📈 투자 의견: 매수
단기 모멘텀 긍정적. 2,620 저항선 돌파 시 추가 상승 가능...

👀 주목 종목/ETF
• KODEX 반도체
• 삼성전자
• TIGER 미국나스닥100
```
