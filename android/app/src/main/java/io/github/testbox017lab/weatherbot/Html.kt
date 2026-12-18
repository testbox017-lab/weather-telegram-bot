package io.github.testbox017lab.weatherbot

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.fromHtml

/** Тексты бота — HTML для Telegram (<b>, <i>, <a>, переводы строк символом \n). */
fun botHtml(text: String): AnnotatedString = AnnotatedString.fromHtml(text.replace("\n", "<br>"))

/** Текст из <pre> (таблица /table): теги убрать, сущности раскрыть, пробелы сохранить. */
fun preText(text: String): String = text
    .replace(Regex("<[^>]+>"), "")
    .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#x27;", "'").replace("&#39;", "'")
    .replace("&amp;", "&")
    .trimEnd()
