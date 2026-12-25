"""各层共用的参数校验与业务错误，协议层决定如何返回。"""


class Problem(Exception):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def require(condition, message="参数不合法", status=400):
    if not condition:
        raise Problem(message, status)
