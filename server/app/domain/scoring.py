BUCKETS = ("0-5", "6-10", "11+")


def points(bucket, runs):
    index = int(runs >= 6) + int(runs >= 11)
    return (10, 3, 0)[abs(index - BUCKETS.index(bucket))]
