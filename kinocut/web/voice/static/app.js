// KinoCut Voice page: browser speech events to the loopback service only. No other host is ever contacted.
(() => {
  'use strict';
  const token = document.getElementById('token');
  const toggle = document.getElementById('toggle');
  const status = document.getElementById('status');
  const transcript = document.getElementById('transcript');
  const spoken = document.getElementById('spoken');
  const Recognizer = window.SpeechRecognition || window.webkitSpeechRecognition;
  // No stylesheet route exists and the CSP forbids inline styles: the two controls reach the 44px tap target via CSSOM.
  for (const control of [token, toggle]) control.style.minHeight = '44px';
  let recognition = null;
  let stream = null;
  let startedAt = 0;
  let queue = Promise.resolve();

  const now = () => (performance.now() - startedAt) / 1000;

  async function post(event) {
    try {
      const response = await fetch('/events', {
        method: 'POST',
        headers: {Authorization: `Bearer ${token.value.trim()}`, 'Content-Type': 'application/json'},
        body: JSON.stringify({events: [event]}),
      });
      if (!response.ok) {
        status.textContent = `HTTP ${response.status}`;
        return;
      }
      const result = await response.json();
      if (result.spoken.length) spoken.textContent = result.spoken[result.spoken.length - 1].text;
      const cut = JSON.parse(result.state).record.active_cut;
      status.textContent = cut ? `${cut.label} is removed.` : 'Listening.';
    } catch (error) {
      status.textContent = 'No connection.';
    }
  }

  // Events are posted one at a time in speech order; parallel requests could reach the service out of order.
  function enqueue(event) {
    queue = queue.then(() => post(event));
  }

  function start() {
    if (!Recognizer) {
      status.textContent = 'Speech recognition is not available in this browser.';
      return;
    }
    if (!token.value.trim()) {
      status.textContent = 'Paste the token first.';
      return;
    }
    navigator.mediaDevices.getUserMedia({audio: true}).then((media) => {
      stream = media;
      recognition = new Recognizer();
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.onresult = (event) => {
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          transcript.textContent = result[0].transcript;
          enqueue({kind: result.isFinal ? 'final' : 'partial', text: result[0].transcript, at: now()});
        }
      };
      recognition.onspeechstart = () => enqueue({kind: 'speech_started', text: '', at: now()});
      recognition.onspeechend = () => enqueue({kind: 'speech_stopped', text: '', at: now()});
      recognition.onend = () => {
        if (recognition) recognition.start();
      };
      recognition.onerror = () => {
        status.textContent = 'Microphone refused.';
      };
      startedAt = performance.now();
      recognition.start();
      toggle.textContent = 'Stop';
      status.textContent = 'Listening.';
    }, () => {
      status.textContent = 'Microphone refused.';
    });
  }

  function stop() {
    const active = recognition;
    recognition = null;
    if (active) active.stop();
    if (stream) stream.getTracks().forEach((track) => track.stop());
    stream = null;
    toggle.textContent = 'Start';
    status.textContent = 'Stopped.';
  }

  toggle.addEventListener('click', () => {
    if (recognition) stop();
    else start();
  });
  token.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') toggle.click();
  });
})();
