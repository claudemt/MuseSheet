from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Optional, Sequence

LANGUAGE_ALIASES = {
    'zh-cn': 'zh', 'zh-sg': 'zh', 'zh-hans': 'zh', 'zh-hant': 'zh', 'cmn': 'zh',
    'zh-tw': 'zh', 'zh-hk': 'yue', 'zh-yue': 'yue', 'yue-hant': 'yue', 'yue-hans': 'yue',
    'jp': 'ja', 'jpn': 'ja', 'eng': 'en', 'spa': 'es', 'fra': 'fr', 'fre': 'fr',
    'deu': 'de', 'ger': 'de', 'ita': 'it', 'kor': 'ko', 'por': 'pt', 'rus': 'ru',
    'lat': 'la', 'zho': 'zh', 'chi': 'zh',
}

SUPPORTED_LANGUAGES = ('zh', 'ja', 'en', 'es', 'fr', 'de', 'it', 'ko', 'pt', 'ru', 'la', 'yue')
LANGUAGE_NAMES = {
    'zh': '中文', 'ja': '日语', 'en': '英文', 'es': '西班牙语', 'fr': '法语',
    'de': '德语', 'it': '意大利语', 'ko': '韩语', 'pt': '葡萄牙语', 'ru': '俄语',
    'la': '拉丁语', 'yue': '粤语',
}

_HUM_TOKENS = {
    'lu', 'lü', 'lv', 'oo', 'ooh', 'oooh', 'oh', 'ohh', 'ah', 'aah', 'ahh',
    'mm', 'mmm', 'hm', 'hmm', 'hum', 'laa', 'naa', 'daa',
    'doo', 'wee', 'woo', 'yaa', 'eh', 'ehe', 'hmph',
    'dm', 'dmm', 'dum', 'dah', 'bum', 'boom', 'nah', 'noo', 'noh', 'mhm',
    'uh', 'uhh', 'ey', 'lala', 'tralala',
}
_HUM_CJK = set('啊阿呀哇嗯唔呜喔哦噢啦咯呐嗨嘿哈呼嗷嘞哟')
_TRILL_TOKENS = {'得儿', '得爾', 'der', 'derr', 'drr', 'trill', 'rr', 'r'}
_TRIVIAL = re.compile(r'^[\W_]+$')

_ROMAJI_DIGRAPHS = {
    'sha': 'しゃ', 'shu': 'しゅ', 'sho': 'しょ', 'she': 'しぇ',
    'cha': 'ちゃ', 'chu': 'ちゅ', 'cho': 'ちょ', 'che': 'ちぇ',
    'ja': 'じゃ', 'ju': 'じゅ', 'jo': 'じょ', 'je': 'じぇ',
    'tsa': 'つぁ', 'tsi': 'つぃ', 'tse': 'つぇ', 'tso': 'つぉ',
    'kya': 'きゃ', 'kyu': 'きゅ', 'kyo': 'きょ',
    'gya': 'ぎゃ', 'gyu': 'ぎゅ', 'gyo': 'ぎょ',
    'nya': 'にゃ', 'nyu': 'にゅ', 'nyo': 'にょ',
    'hya': 'ひゃ', 'hyu': 'ひゅ', 'hyo': 'ひょ',
    'bya': 'びゃ', 'byu': 'びゅ', 'byo': 'びょ',
    'pya': 'ぴゃ', 'pyu': 'ぴゅ', 'pyo': 'ぴょ',
    'mya': 'みゃ', 'myu': 'みゅ', 'myo': 'みょ',
    'rya': 'りゃ', 'ryu': 'りゅ', 'ryo': 'りょ',
    'fa': 'ふぁ', 'fi': 'ふぃ', 'fe': 'ふぇ', 'fo': 'ふぉ',
    'wi': 'うぃ', 'we': 'うぇ', 'wo': 'を',
    'va': 'ヴぁ', 'vi': 'ヴぃ', 'vu': 'ヴ', 've': 'ヴぇ', 'vo': 'ヴぉ',
    'shi': 'し', 'chi': 'ち', 'tsu': 'つ', 'fu': 'ふ', 'ji': 'じ',
    'di': 'ぢ', 'du': 'づ', 'ti': 'てぃ', 'tu': 'とぅ',
}
_ROMAJI_BASIC = {
    'a': 'あ', 'i': 'い', 'u': 'う', 'e': 'え', 'o': 'お',
    'ka': 'か', 'ki': 'き', 'ku': 'く', 'ke': 'け', 'ko': 'こ',
    'sa': 'さ', 'si': 'し', 'su': 'す', 'se': 'せ', 'so': 'そ',
    'ta': 'た', 'te': 'て', 'to': 'と',
    'na': 'な', 'ni': 'に', 'nu': 'ぬ', 'ne': 'ね', 'no': 'の',
    'ha': 'は', 'hi': 'ひ', 'hu': 'ふ', 'he': 'へ', 'ho': 'ほ',
    'ma': 'ま', 'mi': 'み', 'mu': 'む', 'me': 'め', 'mo': 'も',
    'ya': 'や', 'yu': 'ゆ', 'yo': 'よ',
    'ra': 'ら', 'ri': 'り', 'ru': 'る', 're': 'れ', 'ro': 'ろ',
    'wa': 'わ', 'wo': 'を', 'n': 'ん', 'nn': 'ん',
    'ga': 'が', 'gi': 'ぎ', 'gu': 'ぐ', 'ge': 'げ', 'go': 'ご',
    'za': 'ざ', 'zi': 'じ', 'zu': 'ず', 'ze': 'ぜ', 'zo': 'ぞ',
    'da': 'だ', 'de': 'で', 'do': 'ど',
    'ba': 'ば', 'bi': 'び', 'bu': 'ぶ', 'be': 'べ', 'bo': 'ぼ',
    'pa': 'ぱ', 'pi': 'ぴ', 'pu': 'ぷ', 'pe': 'ぺ', 'po': 'ぽ',
}
_ROMAJI = {**_ROMAJI_BASIC, **_ROMAJI_DIGRAPHS}

_WORDS = {
    'en': {
        'the', 'and', 'of', 'to', 'in', 'is', 'it', 'you', 'that', 'was', 'for', 'on',
        'are', 'as', 'with', 'his', 'they', 'at', 'be', 'this', 'have', 'from', 'or',
        'had', 'by', 'but', 'not', 'what', 'all', 'were', 'we', 'when', 'your', 'can',
        'said', 'there', 'each', 'which', 'she', 'do', 'how', 'their', 'if', 'will',
        'up', 'other', 'about', 'out', 'many', 'then', 'them', 'these', 'so', 'some',
        'her', 'would', 'make', 'like', 'him', 'into', 'time', 'has', 'look', 'two',
        'more', 'write', 'go', 'see', 'could', 'people', 'my', 'than', 'first', 'been',
        'call', 'who', 'its', 'now', 'find', 'long', 'down', 'day', 'did', 'get', 'come',
        'made', 'may', 'part', 'over', 'new', 'sound', 'take', 'only', 'little', 'work',
        'know', 'place', 'year', 'live', 'me', 'back', 'give', 'most', 'very', 'after',
        'thing', 'our', 'just', 'name', 'good', 'man', 'think', 'say', 'great', 'where',
        'help', 'through', 'much', 'before', 'line', 'right', 'too', 'mean', 'old', 'any',
        'same', 'tell', 'follow', 'came', 'want', 'show', 'also', 'around', 'form',
        'three', 'small', 'set', 'put', 'end', 'does', 'another', 'well', 'large', 'must',
        'big', 'even', 'such', 'because', 'turn', 'here', 'why', 'ask', 'went', 'men',
        'read', 'need', 'land', 'different', 'home', 'us', 'move', 'try', 'kind', 'hand',
        'picture', 'again', 'change', 'off', 'play', 'spell', 'air', 'away', 'animal',
        'house', 'point', 'page', 'letter', 'mother', 'answer', 'found', 'study', 'still',
        'learn', 'should', 'world', 'high', 'every', 'near', 'add', 'food', 'between',
        'own', 'below', 'country', 'plant', 'last', 'school', 'father', 'keep', 'tree',
        'never', 'start', 'city', 'earth', 'eye', 'light', 'thought', 'head', 'under',
        'story', 'saw', 'left', 'friends', 'beauty', 'beast', 'tale', 'true', 'certain',
        'song', 'music', 'dream', 'heart', 'love', 'night', 'morning', 'sun', 'moon',
        'blue', 'warm', 'tender', 'moment', 'change', 'strange', 'spell', 'bright',
        'wind', 'winds', 'stern', 'main', 'mains', 'rest', 'rose', 'fall', 'falling',
        'rain', 'rains', 'soft', 'softest', 'flame', 'stone', 'world', 'worlds',
        'cold', 'wild', 'free', 'flow', 'flows', 'glow', 'glows', 'slow',
        'slows', 'sky', 'sea', 'seas', 'shore', 'shores', 'stream', 'streams',
        'storm', 'storms', 'flood', 'floods', 'tide', 'tides', 'bank', 'banks',
    },
    'es': {
        'el', 'la', 'los', 'las', 'un', 'una', 'unos', 'unas', 'de', 'del', 'al', 'a',
        'en', 'y', 'e', 'o', 'u', 'que', 'qué', 'quien', 'quién', 'quienes', 'como',
        'cómo', 'cuando', 'cuándo', 'donde', 'dónde', 'por', 'para', 'con', 'sin',
        'sobre', 'entre', 'hasta', 'desde', 'hacia', 'contra', 'según', 'durante',
        'no', 'sí', 'se', 'su', 'sus', 'le', 'les', 'lo', 'me', 'te', 'nos', 'os',
        'mi', 'mis', 'tu', 'tus', 'yo', 'tú', 'él', 'ella', 'ello', 'nosotros',
        'vosotros', 'ellos', 'ellas', 'usted', 'ustedes', 'este', 'esta', 'estos',
        'estas', 'ese', 'esa', 'esos', 'esas', 'aquel', 'aquella', 'esto', 'eso',
        'aquel', 'más', 'menos', 'muy', 'también', 'pero', 'porque', 'pues', 'aunque',
        'mientras', 'si', 'cuando', 'entonces', 'ya', 'aún', 'todavía', 'siempre',
        'nunca', 'nada', 'nadie', 'todo', 'toda', 'todos', 'todas', 'otro', 'otra',
        'otros', 'otras', 'mucho', 'mucha', 'muchos', 'muchas', 'poco', 'poca',
        'pocos', 'pocas', 'tan', 'tanto', 'tanta', 'hay', 'es', 'son', 'era', 'fue',
        'ser', 'estar', 'está', 'están', 'estoy', 'estás', 'somos', 'sois', 'tiene',
        'tienen', 'tengo', 'tienes', 'hacer', 'hace', 'hacen', 'puede', 'pueden',
        'quiero', 'quieres', 'quiere', 'vamos', 'van', 'va', 'voy', 'eres', 'soy',
        'manos', 'ritmo', 'batirlas', 'batir', 'habilmente', 'hábilmente', 'lluvia',
        'agua', 'viento', 'noche', 'día', 'dia', 'sol', 'luna', 'cielo', 'mar',
        'tierra', 'fuego', 'amor', 'vida', 'corazón', 'corazon', 'alma', 'canto',
        'cantar', 'canta', 'baila', 'baile', 'música', 'musica', 'sueño', 'sueña',
        'flor', 'flores', 'pájaro', 'pajaro', 'estrella', 'estrellas', 'luz', 'sombra',
        'bella', 'bello', 'hermosa', 'hermoso', 'dulce', 'triste', 'alegre', 'feliz',
        'ven', 'viene', 'mira', 'mira', 'escucha', 'oye', 'hola', 'gracias', 'adiós',
        'adios', 'buenos', 'buenas', 'días', 'dias', 'noches', 'tardes', 'señor',
        'señora', 'señorita', 'niño', 'niña', 'voz', 'voces', 'sonido', 'palabra',
        'palabras', 'tiempo', 'mundo', 'camino', 'puerta', 'ventana', 'casa', 'mar',
        'playa', 'monte', 'monte', 'río', 'rio', 'llorar', 'llora', 'lluvia', 'caer',
        'cae', 'volar', 'vuela', 'soñar', 'sueña', 'sentir', 'siento', 'sientes',
    },
    'fr': {
        'le', 'la', 'les', 'un', 'une', 'des', 'du', 'de', 'au', 'aux', 'et', 'ou',
        'où', 'est', 'sont', 'suis', 'es', 'sommes', 'êtes', 'était', 'étaient',
        'être', 'avoir', 'ai', 'as', 'a', 'avons', 'avez', 'ont', 'dans', 'sur',
        'sous', 'pour', 'par', 'avec', 'sans', 'chez', 'vers', 'entre', 'comme',
        'que', 'qui', 'quoi', 'dont', 'où', 'quand', 'comment', 'pourquoi', 'ce',
        'cet', 'cette', 'ces', 'cela', 'ça', 'ceci', 'mon', 'ma', 'mes', 'ton', 'ta',
        'tes', 'son', 'sa', 'ses', 'notre', 'nos', 'votre', 'vos', 'leur', 'leurs',
        'je', 'tu', 'il', 'elle', 'on', 'nous', 'vous', 'ils', 'elles', 'me', 'te',
        'se', 'moi', 'toi', 'lui', 'nous', 'vous', 'leur', 'ne', 'pas', 'plus',
        'jamais', 'rien', 'personne', 'tout', 'tous', 'toute', 'toutes', 'très',
        'trop', 'bien', 'mal', 'aussi', 'encore', 'toujours', 'déjà', 'ici', 'là',
        'alors', 'donc', 'mais', 'car', 'ni', 'si', 'oui', 'non', 'bonjour',
        'bonsoir', 'salut', 'merci', 'adieu', 'au', 'revoir', 'monsieur', 'madame',
        'mademoiselle', 'belle', 'beau', 'bête', 'bete', 'amour', 'vie', 'jour',
        'nuit', 'matin', 'soir', 'soleil', 'lune', 'étoile', 'etoile', 'étoiles',
        'ciel', 'mer', 'eau', 'feu', 'terre', 'vent', 'pluie', 'neige', 'fleur',
        'fleurs', 'arbre', 'oiseau', 'chanson', 'chanter', 'chante', 'danse',
        'danser', 'rêve', 'reve', 'rêver', 'coeur', 'cœur', 'âme', 'ame', 'temps',
        'monde', 'main', 'mains', 'yeux', 'voix', 'mot', 'mots', 'lumière',
        'lumiere', 'ombre', 'joie', 'triste', 'heureux', 'heureuse', 'doux', 'douce',
        'petit', 'petite', 'grand', 'grande', 'beau', 'belle', 'joli', 'jolie',
        'oui', 'non', 'voici', 'voilà', 'voila', 'ensemble', 'pourquoi', 'comment',
        'toujours', 'jamais', 'ici', 'loin', 'près', 'pres', 'devant', 'derrière',
        'derriere', 'contre', 'depuis', 'pendant', 'avant', 'après', 'apres',
        'encore', 'enfin', 'peut', 'peuvent', 'faut', 'fait', 'faire', 'dit', 'dire',
        'voir', 'sais', 'sait', 'savoir', 'veux', 'veut', 'vouloir', 'viens',
        'vient', 'venir', 'va', 'vais', 'aller', 'suis', 'es', 'est', 'sommes',
        'êtes', 'sont', 'chantons', 'chantez', 'dansons', 'dansez', 'aimons',
        'aimez', 'aime', 'aiment',
    },
    'de': {
        'der', 'die', 'das', 'den', 'dem', 'des', 'ein', 'eine', 'einen', 'einem',
        'einer', 'eines', 'und', 'oder', 'aber', 'denn', 'weil', 'dass', 'wenn',
        'als', 'wie', 'was', 'wer', 'wo', 'wann', 'warum', 'ist', 'sind', 'war',
        'waren', 'bin', 'bist', 'seid', 'sein', 'wird', 'werden', 'wurde', 'wurden',
        'hat', 'haben', 'hatte', 'hatten', 'habe', 'hast', 'kann', 'können',
        'konnte', 'muss', 'müssen', 'soll', 'sollen', 'will', 'wollen', 'darf',
        'dürfen', 'nicht', 'kein', 'keine', 'keinen', 'keinem', 'keiner', 'ich',
        'du', 'er', 'sie', 'es', 'wir', 'ihr', 'uns', 'euch', 'mich', 'dich', 'sich',
        'mein', 'dein', 'sein', 'ihr', 'unser', 'euer', 'mit', 'von', 'zu', 'zum',
        'zur', 'bei', 'aus', 'auf', 'für', 'im', 'in', 'am', 'an', 'über', 'unter',
        'vor', 'nach', 'durch', 'gegen', 'ohne', 'um', 'bis', 'seit', 'während',
        'auch', 'noch', 'nur', 'schon', 'so', 'da', 'hier', 'dort', 'dann', 'jetzt',
        'immer', 'nie', 'nichts', 'alles', 'viel', 'mehr', 'sehr', 'wieder', 'mal',
        'doch', 'ja', 'nein', 'bitte', 'danke', 'hallo', 'abschied', 'bleib',
        'bleiben', 'abend', 'abends', 'morgen', 'nacht', 'tag', 'sonne', 'mond',
        'stern', 'sterne', 'himmel', 'meer', 'wasser', 'feuer', 'erde', 'wind',
        'regen', 'schnee', 'blume', 'blumen', 'baum', 'vogel', 'lied', 'singen',
        'singt', 'sang', 'tanz', 'tanzen', 'traum', 'träumen', 'herz', 'seele',
        'zeit', 'welt', 'hand', 'hände', 'augen', 'stimme', 'wort', 'worte', 'licht',
        'schatten', 'freude', 'traurig', 'glücklich', 'süß', 'sanft', 'klein',
        'groß', 'schön', 'gut', 'böse', 'still', 'leise', 'laut', 'weit', 'fern',
        'nah', 'hinaus', 'hinein', 'heraus', 'herein', 'hin', 'her', 'oben',
        'unten', 'links', 'rechts', 'zusammen', 'allein', 'frei', 'liebe', 'lieben',
        'liebt', 'leben', 'lebt', 'gehen', 'geht', 'kommen', 'kommt', 'kam',
        'sehen', 'sieht', 'sah', 'hören', 'hört', 'sagen', 'sagt', 'sagte',
        'machen', 'macht', 'geben', 'gibt', 'gab', 'nehmen', 'nimmt', 'finden',
        'findet', 'wissen', 'weiß', 'denken', 'denkt', 'glauben', 'glaubt',
        'fühlen', 'fühlt', 'weinen', 'weint', 'lachen', 'lacht', 'träumen',
        'träumt', 'wandern', 'wandert', 'eilen', 'eilt', 'rufen', 'ruft', 'rief',
    },
    'it': {
        'il', 'lo', 'la', 'i', 'gli', 'le', 'un', 'uno', 'una', 'di', 'del', 'dello',
        'della', 'dei', 'degli', 'delle', 'a', 'al', 'allo', 'alla', 'ai', 'agli',
        'alle', 'da', 'dal', 'dallo', 'dalla', 'dai', 'dagli', 'dalle', 'in', 'nel',
        'nello', 'nella', 'nei', 'negli', 'nelle', 'con', 'su', 'sul', 'sullo',
        'sulla', 'sui', 'sugli', 'sulle', 'per', 'tra', 'fra', 'senza', 'contro',
        'verso', 'che', 'chi', 'cui', 'quale', 'quali', 'cosa', 'come', 'dove',
        'quando', 'quanto', 'perché', 'perche', 'poiché', 'e', 'ed', 'o', 'od', 'ma',
        'però', 'pero', 'anche', 'ancora', 'già', 'gia', 'sempre', 'mai', 'nulla',
        'niente', 'tutto', 'tutti', 'tutta', 'tutte', 'molto', 'molta', 'molti',
        'molte', 'più', 'piu', 'meno', 'poco', 'tanto', 'così', 'cosi', 'non', 'sì',
        'si', 'no', 'sono', 'sei', 'siamo', 'siete', 'essere', 'è', 'e', 'era',
        'erano', 'avere', 'ho', 'hai', 'ha', 'abbiamo', 'avete', 'hanno', 'questo',
        'questa', 'questi', 'queste', 'quello', 'quella', 'quelli', 'quelle', 'mio',
        'mia', 'miei', 'mie', 'tuo', 'tua', 'tuoi', 'tue', 'suo', 'sua', 'suoi',
        'sue', 'nostro', 'nostra', 'vostro', 'vostra', 'io', 'tu', 'lui', 'lei',
        'noi', 'voi', 'loro', 'mi', 'ti', 'ci', 'vi', 'me', 'te', 'lui', 'lei',
        'bene', 'male', 'ciao', 'amore', 'vita', 'giorno', 'notte', 'mattina',
        'sera', 'sole', 'luna', 'stella', 'stelle', 'cielo', 'mare', 'acqua',
        'fuoco', 'terra', 'vento', 'pioggia', 'neve', 'fiore', 'fiori', 'albero',
        'uccello', 'canzone', 'cantare', 'canta', 'ballo', 'ballare', 'danza',
        'sogno', 'sognare', 'cuore', 'anima', 'tempo', 'mondo', 'mano', 'mani',
        'occhi', 'voce', 'parola', 'parole', 'luce', 'ombra', 'gioia', 'triste',
        'felice', 'dolce', 'piccolo', 'piccola', 'grande', 'bello', 'bella',
        'andare', 'vado', 'vai', 'va', 'venire', 'vengo', 'vieni', 'viene', 'vedere',
        'vedo', 'vedi', 'vede', 'sentire', 'sento', 'senti', 'sente', 'dire', 'dico',
        'dici', 'dice', 'fare', 'faccio', 'fai', 'fa', 'avere', 'stare', 'sto',
        'stai', 'sta', 'amare', 'amo', 'ami', 'ama', 'piangere', 'piango', 'ride',
        'ridere', 'rider', 'volare', 'vola', 'sognare', 'sogna', 'cantiamo',
        'cantate', 'balliamo', 'ballate',
    },
    'pt': {
        'o', 'a', 'os', 'as', 'um', 'uma', 'uns', 'umas', 'de', 'do', 'da', 'dos',
        'das', 'em', 'no', 'na', 'nos', 'nas', 'ao', 'aos', 'à', 'às', 'por', 'pelo',
        'pela', 'pelos', 'pelas', 'para', 'com', 'sem', 'sobre', 'entre', 'até',
        'ate', 'desde', 'contra', 'que', 'quem', 'qual', 'quais', 'onde', 'quando',
        'como', 'porque', 'mas', 'mais', 'muito', 'muita', 'muitos', 'muitas',
        'pouco', 'pouca', 'também', 'tambem', 'ainda', 'já', 'ja', 'só', 'so', 'bem',
        'mal', 'não', 'nao', 'sim', 'eu', 'tu', 'ele', 'ela', 'nós', 'nos', 'você',
        'voce', 'vocês', 'voces', 'eles', 'elas', 'meu', 'minha', 'meus', 'minhas',
        'teu', 'tua', 'seu', 'sua', 'seus', 'suas', 'nosso', 'nossa', 'nossos',
        'nossas', 'este', 'esta', 'estes', 'estas', 'esse', 'essa', 'esses', 'essas',
        'isto', 'isso', 'aquele', 'aquela', 'são', 'sao', 'é', 'sou', 'és', 'somos',
        'são', 'está', 'esta', 'estão', 'estou', 'estás', 'ser', 'estar', 'ter',
        'tenho', 'tens', 'tem', 'temos', 'têm', 'tinha', 'foi', 'era', 'eram',
        'fazer', 'faço', 'faz', 'pode', 'podem', 'vai', 'vou', 'vamos', 'vêm',
        'vem', 'ver', 'vejo', 'vê', 'ouvir', 'ouço', 'ouve', 'cantar', 'canto',
        'canta', 'dançar', 'dança', 'sonho', 'sonhar', 'sonha', 'coração', 'coracao',
        'amor', 'vida', 'dia', 'noite', 'manhã', 'manha', 'tarde', 'sol', 'lua',
        'estrela', 'estrelas', 'céu', 'ceu', 'mar', 'água', 'agua', 'fogo', 'terra',
        'vento', 'chuva', 'neve', 'flor', 'flores', 'árvore', 'arvore', 'pássaro',
        'passaro', 'canção', 'cancao', 'alegria', 'triste', 'feliz', 'doce',
        'belo', 'bela', 'bonito', 'bonita', 'pequeno', 'pequena', 'grande', 'luz',
        'sombra', 'tempo', 'mundo', 'mão', 'mao', 'mãos', 'maos', 'olhos', 'voz',
        'palavra', 'palavras', 'obrigado', 'obrigada', 'olá', 'ola', 'adeus',
    },
    'la': {
        'ave', 'maria', 'dominus', 'deus', 'dei', 'gloria', 'sanctus', 'kyrie',
        'eleison', 'christe', 'agnus', 'mundi', 'dona', 'nobis', 'pacem', 'amen',
        'laudate', 'cantate', 'domino', 'magnificat', 'anima', 'mea', 'quia',
        'fecit', 'mihi', 'magna', 'et', 'in', 'ex', 'de', 'ad', 'cum', 'per', 'non',
        'est', 'sunt', 'qui', 'quae', 'quod', 'tu', 'te', 'ego', 'me', 'nos', 'vos',
        'lux', 'vita', 'amor', 'caelum', 'terra', 'mare', 'aqua', 'ignis', 'ventus',
        'sol', 'luna', 'stella', 'stellae', 'flos', 'flores', 'arbor', 'avis',
        'cantus', 'carmen', 'laus', 'pax', 'spes', 'fides', 'caritas', 'cor', 'anima',
        'anima', 'mea', 'tua', 'sua', 'noster', 'vestra', 'gloria', 'in', 'excelsis',
        'benedictus', 'requiem', 'aeternam', 'sancta', 'sancte', 'veni', 'creator',
        'spiritus', 'alleluia', 'hallelujah', 'hosanna', 'puer', 'natus', 'est',
        'virgo', 'mater', 'amt', 'o', 'oh', 'ah',
        'aurum', 'aurumque', 'calida', 'canunt', 'molliter', 'natum', 'gravis',
        'gravisque', 'pura', 'velut', 'angeli', 'angelis', 'canticum', 'hodie',
        'domine', 'deus', 'fili', 'maria', 'gratia', 'plena', 'tecum', 'benedicta',
        'mulieribus', 'fructus', 'ventris', 'tui', 'jesus', 'christus', 'christe',
        'dominus', 'omnipotens', 'sabaoth', 'pleni', 'caeli', 'caelo', 'caelestis',
        'excelsis', 'filio', 'david', 'venit', 'nomine', 'domini',
        'miserere', 'dona', 'eis', 'perpetua', 'luceat', 'requiescant', 'pace',
        'pastores', 'quid', 'vidistis', 'dicite', 'quis', 'apparuit', 'virgine',
        'gaudete', 'laetamini', 'salvator', 'mundi', 'venite', 'adoremus', 'dominum',
        'magnum', 'mysterium', 'admirabile', 'sacramentum', 'quod', 'caelis', 'coepit',
        'terris', 'consummatum', 'ubi', 'caro', 'sanguis', 'sanguine', 'descendit',
        'panis', 'vivus', 'vivet', 'manducat', 'hanc', 'panem', 'verum', 'corpus',
        'passum', 'immolatum', 'cruce', 'homine', 'cuius', 'latus', 'perforatum',
        'fluxit', 'esto', 'praegustatum', 'mortis', 'examine', 'salutaris', 'hostia',
        'quae', 'pandis', 'ostium', 'bella', 'premunt', 'hostilia', 'robur', 'fer',
        'auxilium', 'trinitas', 'una', 'unus', 'sempiterne', 'vivis', 'laudamus',
        'te', 'benedicimus', 'glorificamus', 'propter', 'magnam',
        'gloriam', 'tuam', 'rex', 'pater', 'unigenite', 'agnus', 'dei', 'filius',
        'patris', 'tollis', 'peccata', 'suscipe', 'deprecationem', 'nostram',
        'sedes', 'dexteram', 'quoniam', 'solus', 'altissimus', 'cum', 'sancto',
        'spiritu', 'filii', 'patri', 'spiritui', 'saecula', 'saeculorum', 'sicut',
        'erat', 'principio', 'nunc', 'semper', 'fiat', 'voluntas',
        'nostrum', 'cotidianum', 'dimitte', 'debita', 'nostra', 'nos', 'dimittimus',
        'debitoribus', 'nostris', 'ne', 'inducas', 'tentationem', 'sed', 'libera',
        'malo',
    },
}

_WORDS['de'].update({'abendlied'})
_WORDS['es'].update({'paraiso', 'lluvia', 'habilmente', 'corazon'})
_WORDS['it'].update({'firenze'})
_WORDS.setdefault('ru', set()).update({'svet'})
_WORDS.setdefault('ko', set()).update({'sarang'})
_WORDS['en'].update({'chiaki', 'muse', 'musesheet', 'belle', 'amen'})
_WORDS['es'].update({'alegría', 'alegria', 'gozo', 'gozosa', 'gozoso', 'cantaremos',
                      'cantarán', 'cantaran', 'esperanza', 'libertad', 'paz',
                      'instrumentos', 'musicales', 'voces', 'gentes', 'levanten',
                      'levanta', 'levantar', 'coro'})

_DIACRITICS = {
    'es': set('ñ¿¡áíóú'),
    'fr': set('èêëàâçœîïôùûÿü'),
    'de': set('äöüß'),
    'it': set('ìòù'),
    'pt': set('ãõáâêôç'),
}

_SUFFIXES = {
    'es': (('ción', 3), ('sión', 3), ('dad', 2), ('mente', 1), ('ando', 1), ('iendo', 1), ('ado', 1), ('ido', 1), ('ía', 2)),
    'it': (('zione', 3), ('zione', 3), ('mente', 1), ('ando', 1), ('endo', 1), ('ato', 1), ('ito', 1), ('issimo', 2)),
    'pt': (('ção', 3), ('são', 2), ('dade', 2), ('mente', 1), ('ado', 1), ('ando', 1), ('inho', 2)),
    'fr': (('ment', 1), ('eux', 2), ('euse', 2), ('ière', 2), ('tion', 1)),
    'de': (('ung', 2), ('keit', 3), ('heit', 2), ('lich', 2), ('chen', 2), ('schaft', 3)),
    'en': (('tion', 2), ('ness', 2), ('ing', 1)),
}

_WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*", re.UNICODE)


def normalize_language(value: Optional[str]) -> str:
    if not value or not isinstance(value, str):
        return ''
    low = value.strip().lower().replace('_', '-')
    if not low:
        return ''
    if low in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[low]
    head = low.split('-', 1)[0]
    if low.startswith('yue') or low.startswith('zh-yue'):
        return 'yue'
    return LANGUAGE_ALIASES.get(low, LANGUAGE_ALIASES.get(head, head))


def clean_lyric(text: Optional[str]) -> str:
    if not text:
        return ''
    text = unicodedata.normalize('NFC', text)
    cleaned = _TRIVIAL.sub('', text).strip()
    return cleaned


def is_humming(text: Optional[str]) -> bool:
    s = clean_lyric(text)
    if not s:
        return False
    compact = re.sub(r"[^0-9a-z\u3400-\u9fff]+", '', s.casefold())
    if not compact:
        return False
    if compact in _HUM_TOKENS:
        return True
    if all(ch in _HUM_CJK for ch in compact):
        return True
    if re.fullmatch(r'(?:o+h+|a+h+|e+h+|h+m+|m{2,}|u{2,}|o{2,}|a{2,}|e{2,}|l{2,}|r{2,}'
                    r'|n(?:a{2,}|o{2,})h?|d(?:u{2,}|[mu]{2,})m?|b(?:u{2,}|[mu]{2,})m?'
                    r'|tralala?|lala?)', compact):
        return len(compact) <= 6
    return False


def is_trill(text: Optional[str]) -> bool:
    s = clean_lyric(text)
    if not s:
        return False
    compact = re.sub(r"[^0-9a-z\u3400-\u9fff]+", '', s.casefold())
    return compact in _TRILL_TOKENS or compact == '得儿'


def is_nonlexical(text: Optional[str]) -> bool:
    return is_humming(text) or is_trill(text)


def script_of(text: str) -> str:
    for ch in text:
        if '\u3040' <= ch <= '\u30ff' or '\u31f0' <= ch <= '\u31ff':
            return 'kana'
    for ch in text:
        if '\uac00' <= ch <= '\ud7af' or '\u1100' <= ch <= '\u11ff':
            return 'hangul'
    for ch in text:
        if '\u0400' <= ch <= '\u04ff':
            return 'cyrillic'
    for ch in text:
        if '\u4e00' <= ch <= '\u9fff' or '\u3400' <= ch <= '\u4dbf':
            return 'cjk'
    if any(ch.isalpha() for ch in text):
        return 'latin'
    return 'other'


def _word_scores(text: str) -> dict[str, float]:
    scores = {lang: 0.0 for lang in _WORDS}
    low = text.casefold()
    for ch in low:
        base = unicodedata.normalize('NFD', ch)[0]
        for lang, chars in _DIACRITICS.items():
            if ch in chars:
                scores[lang] += 3.0
            elif base != ch:
                scores[lang] += 0.5
    looks = _WORD_RE.findall(low)
    for word in looks:
        if len(word) < 2:
            continue
        present = [lang for lang, words in _WORDS.items() if word in words]
        weight = 2.5
        if len(word) >= 4:
            weight += 0.5
        if len(word) <= 2:
            weight *= 0.45
        if len(present) > 1:
            weight /= len(present)
        for lang in present:
            scores[lang] += weight
        for lang, suffixes in _SUFFIXES.items():
            for suffix, weight in suffixes:
                if len(word) > len(suffix) + 1 and word.endswith(suffix):
                    scores[lang] += weight
    return scores


def detect_language(text: Optional[str], *, context: Optional[str] = None) -> str:
    context_lang = normalize_language(context)
    s = clean_lyric(text)
    if not s:
        return context_lang
    script = script_of(s)
    if script == 'kana':
        return 'ja'
    if script == 'hangul':
        return 'ko'
    if script == 'cyrillic':
        return 'ru'
    if script == 'cjk':
        if context_lang == 'ja':
            return 'ja'
        if context_lang == 'yue':
            return 'yue'
        return 'zh'
    if script == 'other':
        return context_lang
    if is_humming(s) or is_trill(s):
        return context_lang

    scores = _word_scores(s)
    if context_lang in scores:
        scores[context_lang] += 0.75
    best_lang, best = max(scores.items(), key=lambda item: item[1])
    if context_lang and context_lang != best_lang:
        context_score = scores.get(context_lang, 0.0)
        if context_lang in scores:
            if best >= 3.0 and best - context_score >= 2.0:
                return best_lang
            if best >= 4.5:
                return best_lang
            return context_lang
        if best >= 2.5:
            return best_lang
        return context_lang
    if best >= 2.5:
        return best_lang
    if context_lang in scores:
        return context_lang
    return 'en'


def reconstruct_words(notes) -> dict[tuple, list[tuple[str, list]]]:
    lanes: dict[tuple, list] = {}
    for note in notes:
        if getattr(note, 'rest', False) or not clean_lyric(getattr(note, 'lyric', '')):
            continue
        key = (getattr(note, 'staff', 1), getattr(note, 'voice', 1))
        lanes.setdefault(key, []).append(note)
    grouped: dict[tuple, list[tuple[str, list]]] = {}
    for key in sorted(lanes):
        line = sorted(lanes[key], key=lambda n: (getattr(n, 'on', 0.0),
                                                  getattr(n, 'midi', -1) if getattr(n, 'midi', None) is not None else -1))
        words: list[tuple[str, list]] = []
        buffer: list[str] = []
        buffer_notes: list = []

        def flush():
            if buffer:
                words.append((''.join(buffer), list(buffer_notes)))
                buffer.clear()
                buffer_notes.clear()

        for note in line:
            text = clean_lyric(getattr(note, 'lyric', ''))
            syllabic = getattr(note, 'syllabic', 'single') or 'single'
            if syllabic == 'begin':
                flush()
                buffer.append(text)
                buffer_notes.append(note)
            elif syllabic == 'middle':
                buffer.append(text)
                buffer_notes.append(note)
            elif syllabic == 'end':
                if buffer_notes:
                    buffer.append(text)
                    buffer_notes.append(note)
                    flush()
                else:
                    words.append((text, [note]))
            else:
                flush()
                words.append((text, [note]))
        flush()
        grouped[key] = words
    return grouped


def _dominant_from_entries(entries: Sequence[tuple[str, str]]) -> str:
    votes: Counter[str] = Counter()
    for text, raw in entries:
        code = normalize_language(raw)
        if code:
            votes[code] += 4
            continue
        s = clean_lyric(text)
        if not s or is_humming(s) or is_trill(s):
            continue
        script = script_of(s)
        if script in ('kana',):
            votes['ja'] += 3
        elif script == 'hangul':
            votes['ko'] += 3
        elif script == 'cyrillic':
            votes['ru'] += 3
        elif script == 'cjk':
            votes['zh'] += 2
        elif script == 'latin':
            scores = _word_scores(s)
            best_lang, best = max(scores.items(), key=lambda item: item[1])
            if best >= 2.0:
                votes[best_lang] += min(6.0, best)
            else:
                votes['en'] += 0.25
    if not votes:
        return ''
    return max(votes.items(), key=lambda item: (item[1], item[0]))[0]


def dominant_language(texts: Sequence[Optional[str]],
                      explicit: Sequence[str] = ()) -> str:
    return _dominant_from_entries(list(zip(texts, explicit)))


def _latin_best(text: str) -> tuple[str, float]:
    if script_of(text) != 'latin' or is_humming(text) or is_trill(text):
        return '', 0.0
    scores = _word_scores(text)
    if not scores:
        return '', 0.0
    best_lang, best = max(scores.items(), key=lambda item: item[1])
    return best_lang, best


def _word_span(word_notes) -> tuple[float, float]:
    ons = [float(getattr(n, 'on', 0.0) or 0.0) for n in word_notes]
    ends = [float(getattr(n, 'on', 0.0) or 0.0) + float(getattr(n, 'dur', 0.0) or 0.0)
            for n in word_notes]
    if not ons:
        return 0.0, 0.0
    return min(ons), max(ends)


def _phrase_language_hints(lane_words, dominant: str) -> dict[int, str]:
    hints: dict[int, str] = {}

    def explicit_of(word_notes) -> str:
        return next((normalize_language(getattr(n, 'language', ''))
                     for n in word_notes
                     if normalize_language(getattr(n, 'language', ''))), '')

    entries = []
    for word, word_notes in lane_words:
        best_lang, best = _latin_best(word)
        entries.append({
            'word': word, 'notes': word_notes, 'explicit': explicit_of(word_notes),
            'best_lang': best_lang, 'best': best, 'span': _word_span(word_notes),
        })

    consumed = set()
    fragment_codes: dict[int, str] = {}
    for i in range(len(entries) - 1):
        if i in consumed:
            continue
        a, b = entries[i], entries[i + 1]
        if (a['explicit'] or b['explicit'] or not a['notes'] or not b['notes']
                or not a['word'] or not b['word']):
            continue
        if script_of(a['word']) != 'latin' or script_of(b['word']) != 'latin':
            continue
        if is_humming(a['word']) or is_humming(b['word']):
            continue
        if a['best'] >= 2.5 or b['best'] >= 2.5:
            continue
        gap = b['span'][0] - a['span'][1]
        if gap < -0.01 or gap > 4.0:
            continue
        joined = a['word'] + b['word']
        if len(joined) > 12:
            continue
        scores = _word_scores(joined)
        ranked = sorted(scores.values(), reverse=True)
        best_lang, best = max(scores.items(), key=lambda item: item[1])
        runner_up = ranked[1] if len(ranked) > 1 else 0.0
        if best >= 3.0 and best - runner_up >= 1.5:
            for note in (*a['notes'], *b['notes']):
                hints[id(note)] = best_lang
            fragment_codes[i] = best_lang
            fragment_codes[i + 1] = best_lang
            consumed.add(i)
            consumed.add(i + 1)

    for idx, entry in enumerate(entries):
        if idx in fragment_codes or entry['explicit']:
            continue
        if entry['best_lang'] and entry['best'] >= 2.5:
            continue
        if not entry['notes'] or script_of(entry['word']) != 'latin':
            continue
        scores = _word_scores(entry['word'])
        lo, hi = entry['span']
        neighbors: list[str] = []
        if idx - 1 in fragment_codes:
            _, nhi = entries[idx - 1]['span']
            if -0.01 <= lo - nhi <= 1.0:
                neighbors.append(fragment_codes[idx - 1])
        if idx + 1 in fragment_codes:
            nlo, _ = entries[idx + 1]['span']
            if -0.01 <= nlo - hi <= 1.0:
                neighbors.append(fragment_codes[idx + 1])
        for code in neighbors:
            if code and code != dominant and scores.get(code, 0.0) > 0.0:
                for note in entry['notes']:
                    hints.setdefault(id(note), code)
                break
    return hints


def annotate_notes(notes, *, default: Optional[str] = None) -> str:
    notes = list(notes)
    lane_words = reconstruct_words(notes)
    entries: list[tuple[str, str]] = []
    for words in lane_words.values():
        for word, word_notes in words:
            explicit_code = next((normalize_language(getattr(n, 'language', ''))
                                  for n in word_notes
                                  if normalize_language(getattr(n, 'language', ''))), '')
            entries.append((word, explicit_code))
    if not entries:
        return normalize_language(default)
    dominant = _dominant_from_entries(entries) or normalize_language(default) or ''
    if not dominant:
        dominant = 'zh' if any(script_of(clean_lyric(t)) == 'cjk' for t, _ in entries) else 'en'

    assigned: dict[int, tuple[str, bool]] = {}
    for words in lane_words.values():
        hints = _phrase_language_hints(words, dominant)
        prev_lang = dominant
        for word, word_notes in words:
            explicit_code = next((normalize_language(getattr(n, 'language', ''))
                                  for n in word_notes
                                  if normalize_language(getattr(n, 'language', ''))), '')
            humming = False
            scores: dict[str, float] = {}
            script = script_of(word)
            hint = hints.get(id(word_notes[0])) if word_notes else None
            if explicit_code:
                lang = explicit_code
            elif hint:
                lang = hint
            elif is_humming(word):
                lang = dominant or prev_lang
                humming = True
            elif is_trill(word):
                lang = dominant or prev_lang
            elif script != 'latin':
                lang = detect_language(word, context=prev_lang) or prev_lang
            else:
                scores = _word_scores(word)
                best_lang, best = max(scores.items(), key=lambda item: item[1])
                if prev_lang:
                    prev_score = scores.get(prev_lang, 0.0)
                    if best_lang != prev_lang and best >= 2.8 and best - prev_score >= 1.5:
                        lang = best_lang
                    elif best_lang == dominant and best >= 2.5:
                        lang = dominant
                    elif best < 2.5:
                        lang = dominant or prev_lang
                    else:
                        lang = prev_lang
                elif best >= 2.5:
                    lang = best_lang
                elif dominant:
                    lang = dominant
                else:
                    lang = 'en'
            for note in word_notes:
                own = normalize_language(getattr(note, 'language', ''))
                code = own or lang
                assigned[id(note)] = (code, humming)
                if humming:
                    try:
                        note.humming = True
                    except Exception:
                        pass
                try:
                    note.language = code
                except Exception:
                    pass
            prev_lang = lang

    ordered = sorted(notes, key=lambda x: (x.on, x.staff, x.voice,
                                            x.midi if x.midi is not None else -1))
    last: dict[tuple[int, int], str] = {}
    for n in ordered:
        explicit_code = normalize_language(n.language)
        lane = (n.staff, n.voice)
        if id(n) in assigned:
            lang, _ = assigned[id(n)]
            if explicit_code:
                lang = explicit_code
        elif explicit_code:
            lang = explicit_code
        else:
            lang = last.get(lane, dominant)
        try:
            n.language = lang
        except Exception:
            pass
        last[lane] = lang
    return dominant

def romaji_to_kana(text: str) -> str:
    raw = clean_lyric(text)
    if not raw or any(ord(ch) > 127 for ch in raw):
        return ''
    low = raw.casefold().replace('’', "'")
    low = re.sub(r'[^a-z\-]', '', low)
    if not low:
        return ''
    out = []
    i = 0
    while i < len(low):
        ch = low[i]
        if ch == '-':
            out.append('ー')
            i += 1
            continue
        if ch == "'":
            i += 1
            continue
        if ch == 'n' and i + 1 < len(low) and low[i + 1] not in 'aiueoy':
            out.append('ん')
            i += 1
            continue
        matched = False
        for size in (3, 2, 1):
            piece = low[i:i + size]
            if len(piece) != size:
                continue
            if piece in _ROMAJI:
                out.append(_ROMAJI[piece])
                i += size
                matched = True
                break
        if matched:
            continue
        if ch.isalpha():
            out.append(ch)
            i += 1
            continue
        i += 1
    return ''.join(out)


def japanese_lyric(text: str) -> str:
    s = (text or '').strip('「」『』『』')
    s = s.rstrip('っ') or s
    overrides = {'U': 'う', 'u': 'う', 'ああ': 'あ', 'ぼう': 'ぼ'}
    if s in overrides:
        return overrides[s]
    if any('\u3040' <= ch <= '\u30ff' or '\u4e00' <= ch <= '\u9fff' for ch in s):
        return s
    converted = romaji_to_kana(s)
    if converted:
        return converted
    return s


def humming_lyric(text: str, phonemizer: str) -> str:
    s = (text or '').strip()
    if phonemizer.endswith('DiffSingerChinesePhonemizer'):
        vowels = {'oo': '乌', 'ooh': '乌', 'ah': '啊', 'aah': '啊', 'oh': '喔'}
        return vowels.get(s.casefold(), s)
    if phonemizer.endswith('DiffSingerJapanesePhonemizer'):
        return japanese_lyric(s)
    return s
