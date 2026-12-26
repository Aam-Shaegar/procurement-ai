import shutil
from pathlib import Path
from uuid import uuid4


def create(base: Path):
    sample = base / "sample"
    source = base / "source"
    sample.mkdir(exist_ok=True)
    (sample / "Documents").mkdir(exist_ok=True)
    (sample / "Ext").mkdir(exist_ok=True)
    shutil.copytree(source / "Languages", sample / "Languages", dirs_exist_ok=True)
    conf = (
        (source / "Configuration.xml")
        .read_text("utf-8-sig")
        .replace("<Version/>", "<Version>fixture</Version>")
        .replace(
            "<Language>Русский</Language>",
            "<Language>Русский</Language><CommonModule>УчебнаяПроверка</CommonModule><Document>ЗаказПоставщику</Document>",
        )
    )
    (sample / "Configuration.xml").write_text(conf)
    header = conf[: conf.index("<Configuration ")]

    def field(name, kind="string"):
        qualifiers = {
            "string": "<v8:StringQualifiers><v8:Length>120</v8:Length><v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers>",
            "decimal": "<v8:NumberQualifiers><v8:Digits>16</v8:Digits><v8:FractionDigits>4</v8:FractionDigits><v8:AllowedSign>Any</v8:AllowedSign></v8:NumberQualifiers>",
            "boolean": "",
        }
        return f'<Attribute uuid="{uuid4()}"><Properties><Name>{name}</Name><Type><v8:Type>xs:{kind}</v8:Type>{qualifiers[kind]}</Type></Properties></Attribute>'

    def gen(variant, cat=False):
        key = "Document" + variant
        name = "ЗаказПоставщику" + (".Товары" if cat else "")
        return f'<xr:GeneratedType name="{key}.{name}" category="{variant}"><xr:TypeId>{uuid4()}</xr:TypeId><xr:ValueId>{uuid4()}</xr:ValueId></xr:GeneratedType>'

    properties = "".join(
        field(n)
        for n in "Организация Склад Партнер Контрагент Соглашение Договор Валюта ХозяйственнаяОперация Комментарий".split()
    ) + field("ЦенаВключаетНДС", "boolean")
    fields = (
        field("Номенклатура")
        + field("СтавкаНДС")
        + "".join(
            field(n, "decimal")
            for n in "Количество КоличествоУпаковок Цена Сумма СуммаНДС СуммаСНДС".split()
        )
    )
    types = "".join(gen(k) for k in ("Object", "Ref", "Selection", "List", "Manager"))
    tabtypes = gen("TabularSection", True) + gen("TabularSectionRow", True)
    doc = f"""{header}
    <Document uuid="{uuid4()}">
      <InternalInfo>{types}</InternalInfo>
      <Properties><Name>ЗаказПоставщику</Name><NumberType>String</NumberType><NumberLength>11</NumberLength><Autonumbering>true</Autonumbering><Posting>Deny</Posting></Properties>
      <ChildObjects>{properties}
       <TabularSection uuid="{uuid4()}">
        <InternalInfo>{tabtypes}</InternalInfo>
        <Properties><Name>Товары</Name></Properties>
        <ChildObjects>{fields}</ChildObjects>
       </TabularSection>
      </ChildObjects>
    </Document></MetaDataObject>"""
    (sample / "Documents/ЗаказПоставщику.xml").write_text(doc)
    mod = sample / "CommonModules/УчебнаяПроверка/Ext"
    mod.mkdir(exist_ok=True, parents=True)
    xml = (
        (Path("extension/CommonModules/ПА_Обмен.xml"))
        .read_text()
        .replace("ПА_Обмен", "УчебнаяПроверка")
        .replace("00cf2e44-6cd3-4b14-bcba-246d8df537d5", str(uuid4()))
        .replace("<ServerCall>false", "<ServerCall>true")
    )
    (sample / "CommonModules/УчебнаяПроверка.xml").write_text(xml)
    (mod / "Module.bsl").write_text(Path(__file__).with_name("host.bsl").read_text())
    (sample / "Ext/ManagedApplicationModule.bsl").write_text("""Процедура ПриНачалеРаботыСистемы()
        Попытка
            УчебнаяПроверка.Проверить(ПараметрЗапуска);
        Исключение
            Сообщить(ОписаниеОшибки());
        КонецПопытки;
        ЗавершитьРаботуСистемы(Ложь);
    КонецПроцедуры
    """)
    return sample
