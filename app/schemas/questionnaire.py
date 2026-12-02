from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

ANSWER_MAX_LENGTH = 5000
CUSTOM_QUESTION_MAX_LENGTH = 500


class QuestionnaireCustomItem(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "question": "Какой фильм мы пересматриваем каждый год?",
                    "answer": "«Амели»",
                }
            ]
        }
    )

    question: str = Field(
        min_length=1,
        max_length=CUSTOM_QUESTION_MAX_LENGTH,
        description="Свой вопрос анкеты.",
        examples=["Какой фильм мы пересматриваем каждый год?"],
    )
    answer: str = Field(
        min_length=1,
        max_length=ANSWER_MAX_LENGTH,
        description="Ответ на свой вопрос.",
        examples=["«Амели»"],
    )


class SelfQuestionnaireTasteAndPreferences(BaseModel):
    favorite_food: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимая еда и кухня.",
        examples=["Паста и итальянская кухня"],
    )
    favorite_sweets: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимые сладости.",
        examples=["Тёмный шоколад"],
    )
    favorite_fruits_and_berries: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимые фрукты и ягоды.",
        examples=["Персики и малина"],
    )
    favorite_color: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        validation_alias=AliasChoices("favorite_color", "favorite_color_smell_flowers"),
        description="Любимый цвет.",
        examples=["Синий"],
    )
    favorite_smell: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимый запах.",
        examples=["Сандал"],
    )
    favorite_flowers: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимые цветы.",
        examples=["Пионы"],
    )
    dislikes: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что не нравится.",
        examples=["Громкая музыка по утрам"],
    )
    favorite_drink: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимый напиток: кофе, чай, алкоголь или безалкогольный.",
        examples=["Флэт уайт"],
    )
    favorite_movies: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        validation_alias=AliasChoices("favorite_movies", "favorite_movies_series"),
        description="Любимые фильмы.",
        examples=["«Амели»"],
    )
    favorite_series: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимые сериалы.",
        examples=["«Офис»"],
    )
    favorite_singer_and_band: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        validation_alias=AliasChoices("favorite_singer_and_band", "favorite_music"),
        description="Любимый певец и группа.",
        examples=["Radiohead"],
    )
    favorite_song: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимая песня.",
        examples=["«No Surprises»"],
    )
    favorite_activities: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимые активности и хобби.",
        examples=["Готовить и кататься на велосипеде"],
    )
    shoe_size: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        validation_alias=AliasChoices("shoe_size", "clothing_sizes"),
        description="Размер ноги.",
        examples=["38"],
    )
    clothing_size: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Размер одежды.",
        examples=["M"],
    )
    favorite_leisure_locations: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Любимые локации для досуга: парк, пляж, море, природа, горы.",
        examples=["Парк и набережная"],
    )


class SelfQuestionnaireCharacterAndCommunication(BaseModel):
    stress_recovery: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как восстанавливается после стресса или усталости.",
        examples=["Побыть один и прогуляться"],
    )
    preferred_support: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Какую поддержку предпочитает после тяжёлого дня.",
        examples=["Обнять и выслушать"],
    )
    irritants: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что быстро выводит из себя.",
        examples=["Постоянные уточнения"],
    )
    how_i_show_care: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как выражает заботу.",
        examples=["Готовлю завтрак"],
    )
    how_i_want_care: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как хочет, чтобы о нём заботились.",
        examples=["Писать в течение дня"],
    )
    love_language: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Язык любви: слова, время, подарки, помощь или прикосновения.",
        examples=["Время"],
    )


class SelfQuestionnaireHealthAndHabits(BaseModel):
    health_notes: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Хронические болезни, состояния и аллергии, о которых важно знать.",
        examples=["Аллергия на орехи"],
    )
    habits_to_overcome: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Плохие привычки, с которыми борется.",
        examples=["Поздно ложусь спать"],
    )


class SelfQuestionnaireValuesAndPrinciples(BaseModel):
    sensitive_joke_topics: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Темы, которые лучше не поднимать в шутку.",
        examples=["Семья"],
    )
    meaning_of_being_a_couple: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что значит «быть в паре».",
        examples=["Быть командой"],
    )
    unbreakable_principles: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Незыблемые принципы: что не сделает никогда.",
        examples=["Не обманывать"],
    )
    good_life_meaning: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что значит «хорошая жизнь».",
        examples=["Любимая работа и близкие рядом"],
    )


class SelfQuestionnaireEverydayLifeAndRituals(BaseModel):
    household_irritants: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что раздражает в быту.",
        examples=["Немытая посуда"],
    )
    important_daily_rituals: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Важные утренние и вечерние ритуалы.",
        examples=["Кофе вместе утром"],
    )


class SelfQuestionnaire(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "taste_and_preferences": {
                        "favorite_food": "Паста и итальянская кухня",
                        "favorite_drink": "Флэт уайт",
                    },
                    "character_and_communication": {
                        "love_language": "Время",
                    },
                    "health_and_habits": {
                        "health_notes": "Аллергия на орехи",
                    },
                    "values_and_principles": {
                        "good_life_meaning": "Любимая работа и близкие рядом",
                    },
                    "everyday_life_and_rituals": {
                        "important_daily_rituals": "Кофе вместе утром",
                    },
                    "custom_questions": [
                        {
                            "question": "Какой фильм мы пересматриваем каждый год?",
                            "answer": "«Амели»",
                        }
                    ],
                }
            ]
        }
    )

    taste_and_preferences: SelfQuestionnaireTasteAndPreferences = Field(
        default_factory=SelfQuestionnaireTasteAndPreferences,
        description="Вкусы и предпочтения.",
    )
    character_and_communication: SelfQuestionnaireCharacterAndCommunication = Field(
        default_factory=SelfQuestionnaireCharacterAndCommunication,
        description="Характер и общение.",
    )
    health_and_habits: SelfQuestionnaireHealthAndHabits = Field(
        default_factory=SelfQuestionnaireHealthAndHabits,
        description="Здоровье и привычки.",
    )
    values_and_principles: SelfQuestionnaireValuesAndPrinciples = Field(
        default_factory=SelfQuestionnaireValuesAndPrinciples,
        description="Ценности и принципы.",
    )
    everyday_life_and_rituals: SelfQuestionnaireEverydayLifeAndRituals = Field(
        default_factory=SelfQuestionnaireEverydayLifeAndRituals,
        description="Быт и ритуалы.",
    )
    custom_questions: list[QuestionnaireCustomItem] = Field(
        default_factory=list,
        description="Свои вопросы и ответы в анкете о себе.",
    )


def _group_flat_answers(value: Any, sections: dict[str, tuple[str, ...]]) -> Any:
    if not isinstance(value, dict):
        return value

    grouped = dict(value)
    for section, fields in sections.items():
        legacy = {field: grouped.pop(field) for field in fields if field in grouped}
        if legacy:
            nested = grouped.get(section, {})
            if isinstance(nested, dict):
                grouped[section] = {**legacy, **nested}
    return grouped


class _CoupleQuestionnaireSection(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CoupleMemberMeetingAndHistory(_CoupleQuestionnaireSection):
    first_impression: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Первое впечатление о партнёре. Можно писать в несколько строк.",
        examples=["Показался очень спокойным"],
    )


class CoupleMemberBeingACouple(_CoupleQuestionnaireSection):
    what_i_value_in_relationship: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что я ценю в этих отношениях больше всего. Можно писать в несколько строк.",
        examples=["Поддержку"],
    )
    my_understanding_of_good_relationship: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как я понимаю «хорошие отношения». Можно писать в несколько строк.",
        examples=["Уважение и юмор"],
    )


class CoupleMemberRomanceAndIntimacy(_CoupleQuestionnaireSection):
    my_ideal_evening: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как выглядит мой идеальный вечер вдвоём. Можно писать в несколько строк.",
        examples=["Ужин дома и настольные игры"],
    )
    what_i_consider_care_in_couple: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что я считаю проявлением заботы в паре. Можно писать в несколько строк.",
        examples=["Готовлю завтрак"],
    )


class CoupleMemberQuestionnaire(_CoupleQuestionnaireSection):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "meeting_and_history": {
                        "first_impression": "Показался очень спокойным",
                    },
                    "being_a_couple": {
                        "what_i_value_in_relationship": "Поддержку",
                        "my_understanding_of_good_relationship": "Уважение и юмор",
                    },
                    "romance_and_intimacy": {
                        "my_ideal_evening": "Ужин дома и настольные игры",
                        "what_i_consider_care_in_couple": "Готовлю завтрак",
                    },
                }
            ]
        }
    )

    meeting_and_history: CoupleMemberMeetingAndHistory = Field(
        default_factory=CoupleMemberMeetingAndHistory,
        description="Кто мы и как познакомились.",
    )
    being_a_couple: CoupleMemberBeingACouple = Field(
        default_factory=CoupleMemberBeingACouple,
        description="Что такое «мы».",
    )
    romance_and_intimacy: CoupleMemberRomanceAndIntimacy = Field(
        default_factory=CoupleMemberRomanceAndIntimacy,
        description="Романтика и близость.",
    )

    @model_validator(mode="before")
    @classmethod
    def group_legacy_answers(cls, value: Any) -> Any:
        return _group_flat_answers(
            value,
            {
                "meeting_and_history": ("first_impression",),
                "being_a_couple": (
                    "what_i_value_in_relationship",
                    "my_understanding_of_good_relationship",
                ),
                "romance_and_intimacy": ("my_ideal_evening", "what_i_consider_care_in_couple"),
            },
        )


class CoupleMeetingAndHistory(_CoupleQuestionnaireSection):
    how_we_met: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как мы познакомились — наша версия в 2–3 предложениях.",
        examples=["Познакомились на выставке"],
    )
    nicknames: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как мы называем друг друга, наши прозвища.",
        examples=["Кот и Пингвин"],
    )
    turning_point: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что было переломным моментом в отношениях.",
        examples=["Совместная поездка в Карелию"],
    )


class CoupleBeingACouple(_CoupleQuestionnaireSection):
    definition_of_being_a_couple: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что для нас значит «быть парой» — общее определение.",
        examples=["Команда"],
    )


class CoupleCommunicationAndConflicts(_CoupleQuestionnaireSection):
    conflict_rules: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Как мы договариваемся решать конфликты: пауза, «я-сообщения», без крика.",
        examples=["Не кричать и делать паузу"],
    )
    topics_to_avoid: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Темы, которые мы решили не поднимать в шутку или в ссоре.",
        examples=["Семья"],
    )
    stop_signal: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Наш «сигнал стоп», когда разговор заходит слишком далеко.",
        examples=["Слово «стоп»"],
    )


class CoupleRomanceAndIntimacy(_CoupleQuestionnaireSection):
    romance_examples: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Что для нас «романтика» — конкретные примеры.",
        examples=["Завтрак в постель"],
    )
    traditions: str | None = Field(
        default=None,
        max_length=ANSWER_MAX_LENGTH,
        description="Наши традиции.",
        examples=["Пятничный ужин вместе"],
    )


class CoupleQuestionnaireCustomItem(QuestionnaireCustomItem):
    model_config = ConfigDict(extra="forbid")


class CoupleQuestionnaire(_CoupleQuestionnaireSection):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "meeting_and_history": {
                        "how_we_met": "Познакомились на выставке",
                        "nicknames": "Кот и Пингвин",
                        "turning_point": "Совместная поездка в Карелию",
                    },
                    "being_a_couple": {
                        "definition_of_being_a_couple": "Команда",
                    },
                    "communication_and_conflicts": {
                        "conflict_rules": "Не кричать и делать паузу",
                        "topics_to_avoid": "Семья",
                        "stop_signal": "Слово «стоп»",
                    },
                    "romance_and_intimacy": {
                        "romance_examples": "Завтрак в постель",
                        "traditions": "Пятничный ужин вместе",
                    },
                    "custom_questions": [{"question": "Наша песня?", "answer": "«Yellow»"}],
                }
            ]
        }
    )

    meeting_and_history: CoupleMeetingAndHistory = Field(
        default_factory=CoupleMeetingAndHistory,
        description="Кто мы и как познакомились.",
    )
    being_a_couple: CoupleBeingACouple = Field(
        default_factory=CoupleBeingACouple,
        description="Что такое «мы».",
    )
    communication_and_conflicts: CoupleCommunicationAndConflicts = Field(
        default_factory=CoupleCommunicationAndConflicts,
        description="Общение и конфликты.",
    )
    romance_and_intimacy: CoupleRomanceAndIntimacy = Field(
        default_factory=CoupleRomanceAndIntimacy,
        description="Романтика и близость.",
    )
    custom_questions: list[CoupleQuestionnaireCustomItem] = Field(
        default_factory=list,
        description="Раздел «Прочее». Свои вопросы и ответы в анкете пары.",
    )

    @model_validator(mode="before")
    @classmethod
    def group_legacy_answers(cls, value: Any) -> Any:
        return _group_flat_answers(
            value,
            {
                "meeting_and_history": ("how_we_met", "nicknames", "turning_point"),
                "being_a_couple": ("definition_of_being_a_couple",),
                "communication_and_conflicts": ("conflict_rules", "topics_to_avoid", "stop_signal"),
                "romance_and_intimacy": ("romance_examples", "traditions"),
            },
        )
