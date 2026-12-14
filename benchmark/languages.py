"""Documented COMET coverage and MetricX backbone coverage; no pair guarantees."""
LANGUAGES = dict(line.split('|') for line in '''af|Африкаанс
am|Амхарский
ar|Арабский
as|Ассамский
az|Азербайджанский
be|Белорусский
bg|Болгарский
bn|Бенгальский
br|Бретонский
bs|Боснийский
ca|Каталанский
ceb|Себуанский
co|Корсиканский
cs|Чешский
cy|Валлийский
da|Датский
de|Немецкий
el|Греческий
en|Английский
eo|Эсперанто
es|Испанский
et|Эстонский
eu|Баскский
fa|Персидский
fi|Финский
fr|Французский
fy|Западнофризский
ga|Ирландский
gd|Шотландский гэльский
gl|Галисийский
gu|Гуджарати
ha|Хауса
haw|Гавайский
he|Иврит
hi|Хинди
hmn|Хмонг
hr|Хорватский
ht|Гаитянский креольский
hu|Венгерский
hy|Армянский
id|Индонезийский
ig|Игбо
is|Исландский
it|Итальянский
ja|Японский
jv|Яванский
ka|Грузинский
kk|Казахский
km|Кхмерский
kn|Каннада
ko|Корейский
ku|Курдский (курманджи)
ky|Киргизский
la|Латынь
lb|Люксембургский
lo|Лаосский
lt|Литовский
lv|Латышский
mg|Малагасийский
mi|Маори
mk|Македонский
ml|Малаялам
mn|Монгольский
mr|Маратхи
ms|Малайский
mt|Мальтийский
my|Бирманский
ne|Непальский
nl|Нидерландский
no|Норвежский
ny|Ньянджа (чичева)
om|Оромо
or|Ория
pa|Панджаби
pl|Польский
ps|Пушту
pt|Португальский
ro|Румынский
ru|Русский
sa|Санскрит
sd|Синдхи
si|Сингальский
sk|Словацкий
sl|Словенский
sm|Самоанский
sn|Шона
so|Сомалийский
sq|Албанский
sr|Сербский
st|Сесото
su|Сунданский
sv|Шведский
sw|Суахили
ta|Тамильский
te|Телугу
tg|Таджикский
th|Тайский
tl|Филиппинский
tr|Турецкий
ug|Уйгурский
uk|Украинский
ur|Урду
uz|Узбекский
vi|Вьетнамский
xh|Коса
yi|Идиш
yo|Йоруба
zh|Китайский
zu|Зулу'''.splitlines())

COMET_LANGUAGES = frozenset('af am ar as az be bg bn br bs ca cs cy da de el en eo es et eu fa fi fr fy ga gd gl gu ha he hi hr hu hy id is it ja jv ka kk km kn ko ku ky la lo lt lv mg mk ml mn mr ms my ne nl no om or pa pl ps pt ro ru sa sd si sk sl so sq sr su sv sw ta te th tl tr ug uk ur uz vi xh yi zh'.split())
# Official mT5 prose list: 101 named languages (not the incomplete HF YAML tags).
MT5_LANGUAGES = frozenset('af am ar az be bg bn ca ceb co cs cy da de el en eo es et eu fa fi tl fr fy ga gd gl gu ha haw he hi hmn ht hu hy ig id is it ja jv ka kk km kn ko ku ky la lb lo lt lv mg mi mk ml mn mr ms mt my ne nl no ny pa pl ps pt ro ru sd si sk sl sm sn so sq sr st su sv sw ta te tg th tr uk ur uz vi xh yi yo zh zu'.split())


def available_languages(metrics):
    coverage = {'comet': COMET_LANGUAGES, 'metricx': MT5_LANGUAGES}
    selected = [coverage[m] for m in metrics]
    codes = frozenset.intersection(*selected) if selected else COMET_LANGUAGES & MT5_LANGUAGES
    return sorted(codes, key=lambda code: LANGUAGES[code])


def language_label(code):
    return f'{LANGUAGES[code]} ({code})'


def validate_pair(source, target, metrics):
    allowed = available_languages(metrics)
    if source not in allowed or target not in allowed:
        raise ValueError('Выбранный язык отсутствует в документированном покрытии выбранных метрик.')
    if source == target:
        raise ValueError('Выберите разные языки оригинала и перевода.')
