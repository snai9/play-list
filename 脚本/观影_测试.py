"""Temporary recovery stub for devices which cached the withdrawn test entry."""
from base.spider import Spider


class Spider(Spider):
    def getName(self):
        return '观影测试已暂停'

    def init(self, extend=''):
        pass

    def homeContent(self, filter=False):
        return {'class': [], 'list': []}

    def homeVideoContent(self):
        return {'list': []}

    def categoryContent(self, tid, pg, filter, extend):
        return {'list': [], 'page': 1, 'pagecount': 1, 'limit': 0, 'total': 0}

    def detailContent(self, ids):
        return {'list': []}

    def searchContent(self, key, quick, pg='1'):
        return {'list': []}

    def playerContent(self, flag, id, vipFlags):
        return {'parse': 0, 'jx': 0, 'url': ''}

    def destroy(self):
        pass
