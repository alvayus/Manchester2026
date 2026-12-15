"""Transcription of the trimmed audios and matching with the sentences of Dataset/sentences.txt.

Same method as Auxiliary/test_labeling.ipynb (Whisper 'small' on the CPU, fillers and non-speech removed, contracted and
expanded forms treated as equivalent, best phrase by SequenceMatcher ratio). Each trimmed audio gets a .txt file next to
it with the timed words and the matched phrase, so the audios of each sentence can be selected for training.
"""
import re
from difflib import SequenceMatcher
from pathlib import Path

CONTRACTIONS = {
    'can\'t': ('can', 'not'), 'couldn\'t': ('could', 'not'),
    'didn\'t': ('did', 'not'), 'doesn\'t': ('does', 'not'),
    'don\'t': ('do', 'not'), 'he\'s': ('he', 'is'),
    'i\'m': ('i', 'am'), 'i\'ve': ('i', 'have'),
    'isn\'t': ('is', 'not'), 'it\'s': ('it', 'is'),
    'she\'s': ('she', 'is'), 'that\'s': ('that', 'is'),
    'they\'re': ('they', 'are'), 'they\'ve': ('they', 'have'),
    'wasn\'t': ('was', 'not'), 'we\'re': ('we', 'are'),
    'we\'ve': ('we', 'have'), 'weren\'t': ('were', 'not'),
    'won\'t': ('will', 'not'), 'wouldn\'t': ('would', 'not'),
    'you\'re': ('you', 'are'), 'you\'ve': ('you', 'have'),
}
TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")
FILLER_RE = re.compile(r"\b(?:u+h+m*|u+m+|e+r+m*|h+m+)\b[,.]?", re.IGNORECASE)
NON_SPEECH_RE = re.compile(r"[\[\(\*][^\]\)\*]*[\]\)\*]")
PHRASE_LINE_RE = re.compile(r'^\s*(\d+)\.\s*(.*)$')
RECORDING_NUMBER_RE = re.compile(r'r_(\d+)')


def load_model(model_size='small', device='cpu', compute_type='int8'):
    import logging
    from faster_whisper import WhisperModel
    logging.getLogger('faster_whisper').setLevel(logging.WARNING)  # Its INFO lines (VAD, language) for every audio flood the output
    return WhisperModel(model_size, device=device, compute_type=compute_type)


def transcribe_audio(audio_file, model):
    segments, _ = model.transcribe(str(audio_file), language='en', vad_filter=True, word_timestamps=True)  # Detecting the language sometimes gave Welsh
    return [(word.word, word.start, word.end) for segment in segments for word in segment.words]


def clean_transcription(text):
    text = text.replace('’', "'").replace('‘', "'")
    text = NON_SPEECH_RE.sub(' ', text)
    text = FILLER_RE.sub(' ', text)
    text = re.sub(r'\s+([,.!?;:])', r'\1', text)
    text = re.sub(r'^[\s,.;:-]+', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def clean_words(words):
    cleaned = []
    for word, start, end in words:
        word = clean_transcription(word)
        if word:
            cleaned.append((word, start, end))
    return cleaned


def format_timed_words(words):
    return '\n'.join(f'{start:.3f}\t{end:.3f}\t{word}' for word, start, end in words)


def tokens(text):
    result = []
    for token in TOKEN_RE.findall(text.lower().replace('�', "'")):
        result.extend(CONTRACTIONS.get(token, (token,)))
    return result


def load_phrases(phrases_file):
    """Returns {sentence number: phrase}. A phrase split over several lines repeats its number on each line
    (e.g. '317. ... carefully' and '317. first.'), so lines with the same number are joined."""
    phrases = {}
    for line in Path(phrases_file).read_text(encoding='utf-8-sig').splitlines():
        match = PHRASE_LINE_RE.match(line)
        if match and match.group(2).strip():
            number = int(match.group(1))
            phrases[number] = f"{phrases[number]} {match.group(2).strip()}" if number in phrases else match.group(2).strip()
    if not phrases:
        raise ValueError(f'No phrases found in {phrases_file}')
    return phrases


def tokenize_phrases(phrases):
    return [(number, phrase, tokens(phrase)) for number, phrase in phrases.items()]


def match_phrase(transcription, tokenized_phrases):
    """Returns (sentence number, phrase, similarity in [0, 1]) of the best phrase, or None without words."""
    transcription_tokens = tokens(transcription)
    if not transcription_tokens:
        return None
    best = max(((number, phrase, SequenceMatcher(a=transcription_tokens, b=phrase_tokens, autojunk=False).ratio())
                for number, phrase, phrase_tokens in tokenized_phrases), key=lambda item: item[2])
    return best


def label_audio(audio_file, model, tokenized_phrases):
    """Transcribes a trimmed audio and writes its .txt next to it. Returns (transcription, match)."""
    audio_file = Path(audio_file)
    words = clean_words(transcribe_audio(audio_file, model))
    transcription = ' '.join(word for word, _, _ in words)
    match = match_phrase(transcription, tokenized_phrases)
    content = format_timed_words(words)
    content += f'\n\nTranscription: {transcription if transcription else "(no words)"}'
    if match is None:
        content += '\nMatched phrase: none (the transcription contains no words)'
    else:
        number, phrase, similarity = match
        content += f'\nMatched phrase: {phrase}\nMatched sentence: {number}\nSimilarity: {similarity:.3f}'
    audio_file.with_suffix('.txt').write_text(content.lstrip('\n') + '\n', encoding='utf-8')
    return transcription, match


def read_label(txt_file):
    """Returns (matched sentence number or None, similarity, transcription) of a .txt written by label_audio."""
    text = Path(txt_file).read_text(encoding='utf-8')
    number = re.search(r'^Matched sentence: (\d+)$', text, re.MULTILINE)
    similarity = re.search(r'^Similarity: ([\d.]+)$', text, re.MULTILINE)
    transcription = re.search(r'^Transcription: (.*)$', text, re.MULTILINE)
    return (int(number.group(1)) if number else None, float(similarity.group(1)) if similarity else 0.0,
            transcription.group(1) if transcription else '')


def check_folder_labels(folder):
    """The recordings of a speaker follow the order of sentences.txt, but the first one may be r_0 or r_1, so the usual
    offset between the recording number and the matched sentence is that of most recordings. Returns that offset and
    the labels that do not follow it: [(trimmed audio name, matched sentence or None, similarity, transcription)]."""
    labels = []
    for txt_file in sorted(Path(folder).rglob('*_trimmed.txt')):
        recording = RECORDING_NUMBER_RE.match(txt_file.stem)
        if recording:
            labels.append((txt_file.stem, int(recording.group(1))) + read_label(txt_file))
    offsets = [number - recording for _, recording, number, _, _ in labels if number is not None]
    if not offsets:
        return None, [(name, number, similarity, text) for name, _, number, similarity, text in labels]
    offset = max(set(offsets), key=offsets.count)
    return offset, [(name, number, similarity, text) for name, recording, number, similarity, text in labels
                    if number is None or number - recording != offset]
