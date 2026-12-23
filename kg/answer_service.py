"""Short-lived server-issued answer handles for document and picture requests."""
from __future__ import annotations

import base64
import json
import secrets
import subprocess
import threading
import time
from collections import OrderedDict
from urllib.parse import quote

if __package__:
    from . import answer_export, answer_images, answer_title
    from .report_bridge import BridgeResponse, json_error
else:
    import answer_export, answer_images, answer_title
    from report_bridge import BridgeResponse, json_error

ROUTES = {"/api/answers/hwpx", "/api/answers/figure"}
MAX_EXPORT = 10_000_000


class AnswerService:
    def __init__(self, *, papers_root=None):
        self.papers_root = papers_root
        self.answers = OrderedDict()
        self.lock = threading.Lock()
        self.workers = threading.BoundedSemaphore(2)

    def register(self, question, result):
        if result.get("status") != "completed" or not result.get("presentation") or not result.get("citations"):
            return result
        key = secrets.token_urlsafe(24)
        title = answer_title.for_result(question, result)
        result = dict(result, presentation=dict(result["presentation"], report_title=title))
        with self.lock:
            self.answers[key] = (time.monotonic(), title, result)
            while len(self.answers) > 80:
                self.answers.popitem(last=False)
        return dict(result, answer_id=key)

    def request(self, path, data):
        if path not in ROUTES:
            return json_error(404, "지원하지 않는 저장 주소입니다.")
        key = data.get("answer_id")
        if not isinstance(key, str):
            return json_error(400, "저장할 답변을 골라 주세요.")
        with self.lock:
            record = self.answers.get(key)
        if not record or time.monotonic()-record[0] > 86400:
            return json_error(410, "서버에 답변이 남아 있지 않습니다. HTML 저장은 계속 사용할 수 있습니다.")
        _, title, result = record
        if not self.workers.acquire(blocking=False):
            return json_error(429, "다른 자료를 생성하고 있습니다. 잠시 후 다시 시도해 주세요.")
        try:
            if path.endswith("/figure"):
                if (set(data) != {"answer_id","engine","allow_online"} or data["allow_online"] is not True
                        or data["engine"] not in ("banana","claude")):
                    return json_error(400, "온라인 그림 생성 옵션을 확인해 주세요.")
                name, mime, picture = answer_images.illustrate(result["presentation"], data["engine"])
                return BridgeResponse(200, json.dumps(dict(provider=name, mime=mime,
                    content=base64.b64encode(picture).decode())).encode(), {"Content-Type":"application/json"})
            images = data.get("images", [])
            if set(data)-{"answer_id","images"} or not isinstance(images,list) or len(images)>4:
                return json_error(400, "지원하지 않는 한글 저장 요청입니다.")
            for item in images:
                if not isinstance(item,dict) or not isinstance(item.get("png"),str):
                    raise ValueError
                if item.get("kind") == "online":
                    if item.get("provider") not in ("Claude","Paper Banana","GPT Image"):
                        raise ValueError
                elif (item.get("kind") != "local" or type(item.get("index")) is not int or
                      not 0 <= item["index"] < len(result["presentation"]["figures"])):
                    raise ValueError
            content, count = answer_export.render(title, result, images, papers_root=self.papers_root)
            filename = quote("KG_" + title + ".hwpx", safe="")
            return BridgeResponse(200, content, {"Content-Type":"application/hwp+zip",
                "Content-Disposition":'attachment; filename="KG-answer.hwpx"; filename*=UTF-8\'\'' + filename,
                "X-Review-Count":str(count)})
        except answer_export.OutputError as exc:
            return json_error(502, str(exc))
        except subprocess.TimeoutExpired:
            return json_error(504, "자료 생성 시간이 초과됐습니다. 자동으로 재요청하지 않았습니다.")
        except Exception:
            if path.endswith("/figure"):
                return json_error(502, "온라인 그림을 생성하거나 검증하지 못했습니다. 다시 생성하거나 그림 방식을 "
                                       "오프라인 · SVG로 바꾸면 기본 도식이 보입니다.")
            return json_error(422, "한글 파일을 만들지 못했습니다. 첨부 그림과 답변 형식을 확인해 주세요.")
        finally:
            self.workers.release()
