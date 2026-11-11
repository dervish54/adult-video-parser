from bot.source_menus import (
    aibooru, civitai, civitai_red, civitaiarchive, createporn, fapify,
    goloveai, madeporn, ourdream, pornalchemy, seduced, spicygen, stuffer,
)


SOURCE_MENUS = {module.SITE: module for module in (
    ourdream, goloveai, fapify, pornalchemy, spicygen, seduced, madeporn,
    stuffer, createporn, civitai, civitaiarchive, civitai_red, aibooru,
)}
