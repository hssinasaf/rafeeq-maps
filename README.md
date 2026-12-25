# خرائط رفيق للعراق (بدون إنترنت)

هذا المستودع يبني ملفات الخرائط التي ينزّلها تطبيق [رفيق](https://hssinasaf.github.io/rafeeq/). كل ملف يحتوي الشوارع والمباني والأماكن وبيانات حساب الطريق، ويعمل دون إنترنت بعد تنزيله.

## تحديث الخرائط
يعمل البناء تلقائياً كل شهر. لتشغيله الآن: **Actions** ثم **Build Iraq maps** ثم **Run workflow**. تظهر الملفات بعد انتهائه في **Releases**، ويقرأها التطبيق مباشرة.

## إضافة مكان ناقص (شاحن، محل، محطة)
أضف سطراً في `tools/my_places.csv` ثم أعد البناء:

    name,type,lat,lon
    شاحن المنصور,charging,33.31,44.35

الأنواع المتاحة موجودة في `CATS` داخل `tools/build_map.py`، والمدن وحدودها في `tools/regions.json`.

## المصادر والترخيص
- بيانات الخرائط © مساهمو [OpenStreetMap](https://www.openstreetmap.org/copyright)، بترخيص ODbL. ملفات الخرائط الناتجة تخضع للترخيص نفسه.
- أماكن إضافية من [Overture Maps Foundation](https://overturemaps.org).
