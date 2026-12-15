// AI Quiz Master - Arduino Nano firmware.
// The Nano owns the display and every timer; the PC owns questions and grading.
// Link: 9600 baud, one line per message, fields separated by '|'.
//   PC -> Nano:  Q|id|text|A|B|C|D    RESULT|id|correct|score|answered|correctIndex    END|score|total
//   Nano -> PC:  READY   ANSWER_READY|id   ANSWER|id|0-3   TIMEOUT|id   NEXT|id
// Library: "LiquidCrystal I2C" by Frank de Brabander.

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---- Timing (must match hardware_protocol.py; a unit test checks this) ----
#define QUESTION_PHASE_MS 10000UL
#define OPTION_PHASE_MS 5000UL
#define ANSWER_WINDOW_MS 10000UL
#define FEEDBACK_MS 2500UL
#define SCROLL_STEP_MS 250UL
#define LINE_MAX_BYTES 256
#define DEBOUNCE_MS 25
#define NO_REPLY_MS 5000UL

// ---- Pins ----
#define BTN_A_PIN 2
#define BTN_B_PIN 3
#define BTN_C_PIN 4
#define BTN_D_PIN 5
#define LED_GREEN_PIN 8
#define LED_RED_PIN 9
#define BUZZER_PIN 10

#define COLS 16
#define ID_SIZE 20
#define TEXT_SIZE 64
#define OPT_SIZE 40
#define MAX_FIELDS 8

enum State {
  IDLE,
  SHOW_QUESTION,
  SHOW_OPTION_A,
  SHOW_OPTION_B,
  SHOW_OPTION_C,
  SHOW_OPTION_D,
  WAIT_ANSWER,
  WAIT_RESULT,
  SHOW_FEEDBACK,
  SHOW_FINAL
};

static LiquidCrystal_I2C lcd27(0x27, COLS, 2);
static LiquidCrystal_I2C lcd3F(0x3F, COLS, 2);
static LiquidCrystal_I2C *lcd = 0;

static const uint8_t BTN_PINS[4] = {BTN_A_PIN, BTN_B_PIN, BTN_C_PIN, BTN_D_PIN};

static State state = IDLE;
static unsigned long phaseStart = 0;
static int lastOffset = -1;

static char qId[ID_SIZE];
static char qText[TEXT_SIZE];
static char qOpt[4][OPT_SIZE];

// serial line reader
static char lineBuf[LINE_MAX_BYTES];
static uint16_t lineLen = 0;
static bool lineOverflow = false;

// buttons
static bool rawState[4];
static bool stableState[4];
static unsigned long rawChangedAt[4];
static bool armed = false;  // true once every button was seen released in WAIT_ANSWER

// answer / feedback
static bool timedOut = false;
static bool noReplyShown = false;
static bool lastCorrect = false;

// non-blocking buzzer pattern: alternating on/off durations in ms
static const uint16_t BEEP_OK[] = {120};
static const uint16_t BEEP_BAD[] = {350, 150, 350};
static const uint16_t *beepSteps = 0;
static uint8_t beepCount = 0;
static uint8_t beepIndex = 0;
static unsigned long beepStepStart = 0;

// ---------------------------------------------------------------- display
static void printRow(uint8_t row, const char *text, uint8_t from) {
  char buf[COLS + 1];
  uint8_t i = 0;
  uint8_t len = strlen(text);
  for (; i < COLS; i++) {
    uint8_t at = from + i;
    buf[i] = (at < len) ? text[at] : ' ';
  }
  buf[COLS] = '\0';
  lcd->setCursor(0, row);
  lcd->print(buf);
}

static void clearRows(const char *top, const char *bottom) {
  printRow(0, top, 0);
  printRow(1, bottom, 0);
}

// Scroll offset after `elapsed` ms; static when the text fits in one row.
static int scrollOffset(const char *text, unsigned long elapsed) {
  int len = strlen(text);
  if (len <= COLS) return 0;
  unsigned long step = elapsed / SCROLL_STEP_MS;
  int maxOffset = len - COLS;
  return (step > (unsigned long)maxOffset) ? maxOffset : (int)step;
}

static void renderQuestion(unsigned long elapsed, bool force) {
  int len = strlen(qText);
  if (len <= 2 * COLS) {
    if (!force) return;
    printRow(0, qText, 0);
    printRow(1, qText, COLS);
    return;
  }
  int offset = scrollOffset(qText, elapsed);
  if (!force && offset == lastOffset) return;
  lastOffset = offset;
  printRow(0, "Question:", 0);
  printRow(1, qText, offset);
}

static void renderOption(uint8_t index, unsigned long elapsed, bool force) {
  int offset = scrollOffset(qOpt[index], elapsed);
  if (!force && offset == lastOffset) return;
  lastOffset = offset;
  if (force) {
    char label[12];
    snprintf(label, sizeof(label), "Option %c:", 'A' + index);
    printRow(0, label, 0);
  }
  printRow(1, qOpt[index], offset);
}

// ---------------------------------------------------------------- outputs
static void outputsOff() {
  digitalWrite(LED_GREEN_PIN, LOW);
  digitalWrite(LED_RED_PIN, LOW);
  digitalWrite(BUZZER_PIN, LOW);
  beepSteps = 0;
}

static void startBeep(const uint16_t *steps, uint8_t count) {
  beepSteps = steps;
  beepCount = count;
  beepIndex = 0;
  beepStepStart = millis();
  digitalWrite(BUZZER_PIN, HIGH);
}

static void updateBeep() {
  if (!beepSteps) return;
  if (millis() - beepStepStart < beepSteps[beepIndex]) return;
  beepIndex++;
  if (beepIndex >= beepCount) {
    beepSteps = 0;
    digitalWrite(BUZZER_PIN, LOW);
    return;
  }
  beepStepStart = millis();
  digitalWrite(BUZZER_PIN, (beepIndex % 2 == 0) ? HIGH : LOW);
}

// ---------------------------------------------------------------- serial out
static void sendId(const __FlashStringHelper *kind) {
  Serial.print(kind);
  Serial.print('|');
  Serial.print(qId);
}

static void sendAnswer(uint8_t index) {
  sendId(F("ANSWER"));
  Serial.print('|');
  Serial.print(index);
  Serial.print('\n');
}

static void sendSimple(const __FlashStringHelper *kind) {
  sendId(kind);
  Serial.print('\n');
}

// ---------------------------------------------------------------- state changes
static void enterState(State next) {
  state = next;
  phaseStart = millis();
  lastOffset = -1;
  switch (next) {
    case IDLE:
      outputsOff();
      clearRows("AI Quiz Master", "Waiting for PC");
      break;
    case SHOW_QUESTION:
      outputsOff();
      renderQuestion(0, true);
      break;
    case SHOW_OPTION_A:
    case SHOW_OPTION_B:
    case SHOW_OPTION_C:
    case SHOW_OPTION_D:
      renderOption(next - SHOW_OPTION_A, 0, true);
      break;
    case WAIT_ANSWER:
      armed = false;
      clearRows("Press A B C D", "Time left: 10s");
      sendSimple(F("ANSWER_READY"));
      break;
    case WAIT_RESULT:
      noReplyShown = false;
      clearRows("Checking...", "");
      break;
    default:
      break;
  }
}

static uint8_t splitFields(char *s, char **fields) {
  uint8_t n = 0;
  fields[n++] = s;
  for (; *s && n < MAX_FIELDS + 1; s++) {
    if (*s == '|') {
      *s = '\0';
      fields[n++] = s + 1;
    }
  }
  return n;
}

static void copyField(char *dest, size_t size, const char *src) {
  strncpy(dest, src, size - 1);
  dest[size - 1] = '\0';
}

static void handleQuestion(char **f, uint8_t n) {
  if (n != 7 || f[1][0] == '\0') return;  // malformed: ignore, PC will time out
  copyField(qId, sizeof(qId), f[1]);
  copyField(qText, sizeof(qText), f[2]);
  for (uint8_t i = 0; i < 4; i++) copyField(qOpt[i], sizeof(qOpt[i]), f[3 + i]);
  enterState(SHOW_QUESTION);
}

static void handleResult(char **f, uint8_t n) {
  if (n != 6 || state != WAIT_RESULT) return;
  if (strcmp(f[1], qId) != 0) return;  // stale result for another question
  noReplyShown = false;  // a slow PC that answers after "No PC reply" is still accepted
  lastCorrect = (f[2][0] == '1');
  int score = atoi(f[3]);
  int answered = atoi(f[4]);
  int correctIndex = atoi(f[5]);
  if (correctIndex < 0 || correctIndex > 3) correctIndex = 0;

  char top[COLS + 1];
  char bottom[COLS + 1];
  snprintf(top, sizeof(top), "%s", lastCorrect ? "Correct!" : (timedOut ? "Time up!" : "Wrong!"));
  snprintf(bottom, sizeof(bottom), "Answer: %c %d/%d", 'A' + correctIndex, score, answered);
  clearRows(top, bottom);
  if (lastCorrect) {
    digitalWrite(LED_GREEN_PIN, HIGH);
    startBeep(BEEP_OK, 1);
  } else {
    digitalWrite(LED_RED_PIN, HIGH);
    startBeep(BEEP_BAD, 3);
  }
  enterState(SHOW_FEEDBACK);
}

static void handleEnd(char **f, uint8_t n) {
  if (n != 3) return;
  char top[COLS + 1];
  snprintf(top, sizeof(top), "Score: %d/%d", atoi(f[1]), atoi(f[2]));
  outputsOff();
  clearRows(top, "Quiz finished");
  state = SHOW_FINAL;
  phaseStart = millis();
}

static void handleLine(char *line) {
  char *f[MAX_FIELDS + 2];
  uint8_t n = splitFields(line, f);
  if (strcmp(f[0], "Q") == 0) handleQuestion(f, n);
  else if (strcmp(f[0], "RESULT") == 0) handleResult(f, n);
  else if (strcmp(f[0], "END") == 0) handleEnd(f, n);
  // anything else (boot noise, unknown commands) is ignored
}

static void readSerial() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n') {
      if (!lineOverflow && lineLen > 0) {
        lineBuf[lineLen] = '\0';
        handleLine(lineBuf);
      }
      lineLen = 0;
      lineOverflow = false;
    } else if (c >= 0x20 && c <= 0x7e) {
      if (lineLen < LINE_MAX_BYTES - 1) lineBuf[lineLen++] = c;
      else lineOverflow = true;  // too long: discard the whole line
    }
    // '\r' and non-printable bytes are dropped
  }
}

// ---------------------------------------------------------------- buttons
// Returns 0-3 on a debounced new press, -1 otherwise.
static int pollButtons() {
  unsigned long now = millis();
  int pressed = -1;
  bool anyDown = false;
  for (uint8_t i = 0; i < 4; i++) {
    bool down = (digitalRead(BTN_PINS[i]) == LOW);
    if (down != rawState[i]) {
      rawState[i] = down;
      rawChangedAt[i] = now;
    }
    if (now - rawChangedAt[i] >= DEBOUNCE_MS && stableState[i] != rawState[i]) {
      stableState[i] = rawState[i];
      if (stableState[i] && pressed < 0) pressed = i;
    }
    if (stableState[i]) anyDown = true;
  }
  if (!armed) {
    if (!anyDown) armed = true;  // ignore buttons already held when the window opened
    return -1;
  }
  return pressed;
}

// ---------------------------------------------------------------- setup / loop
static bool i2cPresent(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission() == 0;
}

static void haltWithRedLed() {
  // No LCD found: stay silent on the link so the PC reports "no READY".
  for (;;) {
    digitalWrite(LED_RED_PIN, (millis() / 300) % 2 ? HIGH : LOW);
  }
}

void setup() {
  for (uint8_t i = 0; i < 4; i++) pinMode(BTN_PINS[i], INPUT_PULLUP);
  pinMode(LED_GREEN_PIN, OUTPUT);
  pinMode(LED_RED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  outputsOff();

  Serial.begin(9600);
  Wire.begin();
  if (i2cPresent(0x27)) lcd = &lcd27;
  else if (i2cPresent(0x3F)) lcd = &lcd3F;
  else haltWithRedLed();
  lcd->init();
  lcd->backlight();
  enterState(IDLE);
  Serial.print(F("READY\n"));
}

void loop() {
  readSerial();
  updateBeep();
  unsigned long elapsed = millis() - phaseStart;

  switch (state) {
    case SHOW_QUESTION:
      renderQuestion(elapsed, false);
      if (elapsed >= QUESTION_PHASE_MS) enterState(SHOW_OPTION_A);
      break;
    case SHOW_OPTION_A:
    case SHOW_OPTION_B:
    case SHOW_OPTION_C:
    case SHOW_OPTION_D:
      renderOption(state - SHOW_OPTION_A, elapsed, false);
      if (elapsed >= OPTION_PHASE_MS) {
        enterState(state == SHOW_OPTION_D ? WAIT_ANSWER : (State)(state + 1));
      }
      break;
    case WAIT_ANSWER: {
      int pressed = pollButtons();
      if (pressed >= 0) {
        timedOut = false;
        sendAnswer(pressed);
        enterState(WAIT_RESULT);
      } else if (elapsed >= ANSWER_WINDOW_MS) {
        timedOut = true;
        sendSimple(F("TIMEOUT"));
        enterState(WAIT_RESULT);
      } else {
        static int shownSeconds = -1;
        int left = (int)((ANSWER_WINDOW_MS - elapsed + 999) / 1000);
        if (left != shownSeconds) {
          shownSeconds = left;
          char row[COLS + 1];
          snprintf(row, sizeof(row), "Time left: %ds", left);
          printRow(1, row, 0);
        }
      }
      break;
    }
    case WAIT_RESULT:
      if (!noReplyShown && elapsed >= NO_REPLY_MS) {
        noReplyShown = true;  // only a new Q or END gets us out of here
        clearRows("No PC reply", "Waiting...");
      }
      break;
    case SHOW_FEEDBACK:
      if (elapsed >= FEEDBACK_MS) {
        // Draw first, send NEXT last: the PC answers NEXT with Q at once, and
        // slow LCD writes after NEXT would overflow the 64-byte serial RX buffer.
        outputsOff();
        state = IDLE;
        phaseStart = millis();
        lastOffset = -1;
        clearRows("Next question...", "");
        sendSimple(F("NEXT"));
      }
      break;
    default:
      break;  // IDLE and SHOW_FINAL wait for the PC
  }
}
