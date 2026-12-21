import { describe, expect, it } from 'vitest'
import { parseVideoSpan } from '@/utils/zhixingVideoTime'

describe('知行视频原片时段', () => {
  it('parses the supported separators and resolves fractional seconds to millisecond precision', () => {
    expect(parseVideoSpan('00:00-00:00.001', 1)).toEqual({start:0, end:0.001})
    expect(parseVideoSpan(' 01:02.1 – 01:02.25 ', 63000)).toEqual({start:62.1, end:62.25})
    expect(parseVideoSpan('01:02:03.007—01:02:04', 3724000)).toEqual({start:3723.007, end:3724})
  })

  it('permits up to four digits for total minutes or hours but enforces two-digit clock minutes', () => {
    expect(parseVideoSpan('60:00-1234:59', 74099000)).toEqual({start:3600, end:74099})
    expect(parseVideoSpan('0100:00:00-0100:00:01', 360001000)).toEqual({start:360000, end:360001})
    expect(parseVideoSpan('01:60:00-02:15:00', 86400000)).toBeUndefined()
    expect(parseVideoSpan('01:001:00-02:00:00', 86400000)).toBeUndefined()
  })

  it('clips end overshoot up to 100 ms, rejecting larger overruns and starts at or past the end', () => {
    expect(parseVideoSpan('00:59.999-01:00.100', 60000)).toEqual({start:59.999, end:60})
    expect(parseVideoSpan('00:59.999-01:00.101', 60000)).toBeUndefined()
    expect(parseVideoSpan('01:00-01:00.01', 60000)).toBeUndefined()
    expect(parseVideoSpan('01:00.001-01:00.01', 60000)).toBeUndefined()
  })

  it.each([
    '', '00:01', '00:00:1-00:02', '0:01-00:03', '00:01-00:60',
    '00:01-00:01.000', '00:02-00:01', '00:00-00:01-00:02', '00:00-00:01.1234',
    '00:00~00:03', '00:00-00:01abc', '００:０１-00:03', '00000:00-00:10',
    '00:00-00:01' + ' '.repeat(54)
  ])('rejects invalid spans %j', span => {
    expect(parseVideoSpan(span, 60000)).toBeUndefined()
  })

  it('ignores invalid media durations', () => {
    for (const value of [0, -1, NaN, Infinity, 1000.2]) {
      expect(parseVideoSpan('00:00-00:01', value)).toBeUndefined()
    }
  })
})
